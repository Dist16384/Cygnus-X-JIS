#!/usr/bin/env python3
"""キーマップの取り違えを探す検査(ビルドしなくても読める部分)。

使い方:
  python3 tests/check_keymap.py            # 検査して、承認済みの文字表と比べる
  python3 tests/check_keymap.py --update   # 文字表(tests/keymap_jis.txt)を今の内容で作り直す
  python3 tests/check_keymap.py --compare 別の.keymap --other-layout us --layers 1-6
                                           # 別のキーマップと「出る文字」を位置ごとに比べる

終了コード: 誤り(ERROR)があれば 1。注意(WARN)だけなら 0。
"""

import argparse
import difflib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import keymaplib as K  # noqa: E402

SNAPSHOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keymap_jis.txt")

LAYER_ARG = {"mo": 0, "lt": 0, "to": 0, "tog": 0, "sl": 0}  # レイヤー番号を取る引数の位置
MOMENTARY = {"mo", "lt"}  # 押している間だけレイヤーが変わる
KEY_ARG = {"kp": 0, "lt": 1, "mt": 1, "kt": 0, "sk": 0}
MOUSE = {1: "左クリック", 2: "右クリック", 4: "中クリック", 8: "戻る", 16: "進む"}
# 名前が「Shift付きの記号」を表すキー。US 配列前提の名前なので JIS では別の文字になりやすい
SHIFTED_SYMBOL_NAMES = {
    "EXCLAMATION", "EXCL", "AT_SIGN", "AT", "HASH", "POUND", "DOLLAR", "DLLR", "PERCENT", "PRCNT",
    "CARET", "AMPERSAND", "AMPS", "ASTERISK", "ASTRK", "STAR", "LEFT_PARENTHESIS", "LPAR",
    "RIGHT_PARENTHESIS", "RPAR", "UNDERSCORE", "UNDER", "PLUS", "LEFT_BRACE", "LBRC",
    "RIGHT_BRACE", "RBRC", "PIPE", "PIPE2", "COLON", "DOUBLE_QUOTES", "DQT", "TILDE", "TILDE2",
    "LESS_THAN", "LT", "GREATER_THAN", "GT", "QUESTION", "QMARK",
}


def parse_layers(spec, n):
    if not spec:
        return list(range(n))
    out = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


class Checker:
    def __init__(self, km, tf, layout="jis"):
        self.km, self.tf, self.layout = km, tf, layout
        self.errors, self.warns = [], []
        exprs = []
        for _, binds in km.layers:
            for b in binds:
                exprs += b[1:]
        for c in km.combos:
            for b in c["bindings"]:
                exprs += b[1:]
        self.vals = K.resolve_values(exprs, km.defines)

    def err(self, msg):
        self.errors.append(msg)

    def warn(self, msg):
        self.warns.append(msg)

    def where(self, layer, pos):
        return f"レイヤー{layer}({self.km.layers[layer][0]}) キー位置{pos}"

    def layer_of(self, b):
        name = b[0]
        if name in LAYER_ARG and len(b) > 1:
            return self.km.layer_index(b[1 + LAYER_ARG[name]])
        if name in self.km.custom and "hold-tap" in self.km.custom[name] and len(b) > 1:
            return self.km.layer_index(b[1])  # 自作ホールドタップ(長押しでレイヤー)
        return None

    def label(self, b, layout=None):
        layout = layout or self.layout
        name, args = b[0], b[1:]
        v = lambda i: self.vals.get(args[i]) if i < len(args) else None  # noqa: E731
        t = lambda i: K.key_text(v(i), layout)  # noqa: E731
        if name == "trans":
            return "・"
        if name == "none":
            return "×"
        if name == "kp":
            return t(0)
        if name == "lt":
            return f"{t(1)}/L{args[0]}"
        if name == "mo":
            return f"L{args[0]}"
        if name == "to":
            return f"→L{args[0]}"
        if name == "tog":
            return f"L{args[0]}切替"
        if name == "sl":
            return f"L{args[0]}一回"
        if name == "mt":
            return f"{t(1)}/{t(0)}"
        if name == "kt":
            return f"{t(0)}(押すたび切替)"
        if name == "sk":
            return f"{t(0)}(一回)"
        if name == "mkp":
            return MOUSE.get(v(0), f"マウス{args[0]}")
        if name == "bt":
            sel = {"BT_CLR": "BT消去", "BT_CLR_ALL": "BT全消去", "BT_NXT": "BT次", "BT_PRV": "BT前"}
            if args and args[0] == "BT_SEL":
                return f"BT{args[1]}"
            return sel.get(args[0] if args else "", "BT " + " ".join(args))
        return "&" + " ".join(b)

    # ------------------------------------------------------------ 検査
    def run(self):
        km, tf = self.km, self.tf
        n = len(tf.rc)
        nl = len(km.layers)
        # 1) マトリクスの対応表
        seen = {}
        for i, (r, c) in enumerate(tf.rc):
            if not (0 <= r < tf.rows and 0 <= c < tf.cols):
                self.err(f"マトリクス: キー位置{i} の RC({r},{c}) が {tf.rows}行x{tf.cols}列 の外です")
            if (r, c) in seen:
                self.err(f"マトリクス: キー位置{seen[(r, c)]} と {i} が同じ RC({r},{c}) です")
            seen[(r, c)] = i
        if tf.physical_count is not None and tf.physical_count != n:
            self.err(f"物理配置のキー数 {tf.physical_count} とマトリクスのキー数 {n} が違います")
        # 2) 各レイヤーのキー数
        for li, (name, binds) in enumerate(km.layers):
            if len(binds) != n:
                self.err(f"レイヤー{li}({name}) の割り当てが {len(binds)} 個です(キーは {n} 個)。"
                         "行の途中で1つ抜けたり増えたりすると、それ以降のキーが全部ずれます")
        # 3) レイヤー番号と、押している間だけ切り替えるキー
        refs = {}
        for li, (name, binds) in enumerate(km.layers):
            for p, b in enumerate(binds):
                tgt = self.layer_of(b)
                if tgt is None:
                    continue
                refs.setdefault(li, set()).add(tgt)
                if not (0 <= tgt < nl):
                    self.err(f"{self.where(li, p)}: 存在しないレイヤー{tgt} を指しています")
                    continue
                if b[0] in MOMENTARY or b[0] in km.custom:
                    if p < len(km.layers[tgt][1]):
                        tb = km.layers[tgt][1][p]
                        if tb[0] not in ("trans", "none") and tb != b:
                            self.warn(f"{self.where(li, p)} は長押しでレイヤー{tgt} に入りますが、"
                                      f"レイヤー{tgt} の同じ位置が「{self.label(tb)}」です。"
                                      "押している間に別の動作が重なります(通常は ・ にします)")
        # 4) どこからも入れないレイヤー
        roots = {0}
        try:
            ov = K.strip_comments(open(K.R_OVERLAY, encoding="utf-8").read())
            for key in ("automouse-layer", "scroll-layers"):
                m = re.search(key + r"\s*=\s*<([^>]*)>", ov)
                if m:
                    roots |= {int(x) for x in m.group(1).split()}
        except OSError:
            pass
        reach, todo = set(), list(roots)
        while todo:
            x = todo.pop()
            if x in reach:
                continue
            reach.add(x)
            todo += [y for y in refs.get(x, ()) if 0 <= y < nl]
        for li in range(nl):
            if li not in reach:
                self.warn(f"レイヤー{li}({km.layers[li][0]}) にはどのキーからも入れません")
        # 5) レイヤーの名前(#define)と番号のずれ
        for dn, dv in km.defines.items():
            if not dv.isdigit():
                continue
            for li, (name, _) in enumerate(km.layers):
                if name.upper() == dn.upper() and li != int(dv):
                    self.warn(f"#define {dn} {dv} ですが、{name} レイヤーは実際には {li} 番目です。"
                              f"今後 {dn} という名前でレイヤーを指すと別のレイヤーになります")
        # 6) 個別のキー
        for li, (name, binds) in enumerate(km.layers):
            for p, b in enumerate(binds):
                if b[0] == "kt":
                    self.warn(f"{self.where(li, p)}: &kt {' '.join(b[1:])} は押すたびに"
                              "「押しっぱなし」と「離す」が切り替わるキーです。&kp の打ち間違いでないか確認してください")
                if b[0] in KEY_ARG:
                    i = KEY_ARG[b[0]]
                    if i < len(b) - 1:
                        a = b[1 + i]
                        if self.vals.get(a) is None:
                            self.err(f"{self.where(li, p)}: キー名 {a} を数値にできません")
                        elif self.layout == "jis" and a in SHIFTED_SYMBOL_NAMES:
                            us = K.key_text(self.vals[a], "us")
                            jis = K.key_text(self.vals[a], "jis")
                            if us != jis:
                                self.warn(f"{self.where(li, p)}: {a} は US 配列の名前({us})ですが、"
                                          f"JIS 配列のパソコンでは「{jis}」が出ます")
        # 7) コンボ
        for c in km.combos:
            ps = c["positions"]
            if len(set(ps)) != len(ps):
                self.err(f"コンボ {c['name']}: 同じキー位置が重複しています {ps}")
            for p in ps:
                if not (0 <= p < n):
                    self.err(f"コンボ {c['name']}: キー位置{p} は存在しません")
            for b in c["bindings"]:
                for a in b[1:]:
                    if self.layout == "jis" and a in SHIFTED_SYMBOL_NAMES:
                        us, jis = K.key_text(self.vals[a], "us"), K.key_text(self.vals[a], "jis")
                        if us != jis:
                            self.warn(f"コンボ {c['name']}: {a} は US の「{us}」の名前ですが、"
                                      f"JIS では「{jis}」が出ます")
        return not self.errors

    # ------------------------------------------------------------ 文字表
    def table(self):
        lines = [f"# {os.path.basename(self.km.path)} を {self.layout.upper()} 配列のパソコンにつないだとき"
                 "に出る文字(キー位置の順)",
                 "# ・=下のレイヤーと同じ  ×=何もしない  A/L1=押すとA・長押しでレイヤー1",
                 "# このファイルは自動生成です。キーマップを意図して変えたときだけ作り直します。", ""]
        for li, (name, binds) in enumerate(self.km.layers):
            lines.append(f"## レイヤー{li} {name}")
            p = 0
            for ri, rl in enumerate(self.tf.row_lengths):
                cells = [f"{q}:{self.label(binds[q])}" for q in range(p, min(p + rl, len(binds)))]
                lines.append(f"段{ri + 1}  " + "  ".join(cells))
                p += rl
            lines.append("")
        for c in self.km.combos:
            lines.append(f"コンボ {c['name']}: {'+'.join(map(str, c['positions']))} → "
                         + " ".join(self.label(b) for b in c["bindings"]))
        return "\n".join(lines).rstrip() + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keymap", default=K.KEYMAP)
    ap.add_argument("--layout", default="jis", choices=["jis", "us"])
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--compare")
    ap.add_argument("--other-layout", default="us", choices=["jis", "us"])
    ap.add_argument("--layers")
    a = ap.parse_args()

    tf = K.Transform()
    ck = Checker(K.Keymap(a.keymap), tf, a.layout)
    ok = ck.run()
    gh = os.environ.get("GITHUB_ACTIONS") == "true"
    for e in ck.errors:
        print(("::error title=キーマップ検査::" if gh else "ERROR: ") + e)
    for w in ck.warns:
        print(("::warning title=キーマップ検査::" if gh else "WARN:  ") + w)
    print(f"静的検査: 誤り {len(ck.errors)} 件 / 注意 {len(ck.warns)} 件")

    if a.compare:
        other = Checker(K.Keymap(a.compare), tf, a.other_layout)
        diffs = 0
        for li in parse_layers(a.layers, min(len(ck.km.layers), len(other.km.layers))):
            mine, theirs = ck.km.layers[li][1], other.km.layers[li][1]
            for p in range(max(len(mine), len(theirs))):
                x = ck.label(mine[p]) if p < len(mine) else "(なし)"
                y = other.label(theirs[p]) if p < len(theirs) else "(なし)"
                if x != y:
                    diffs += 1
                    print(f"違い: レイヤー{li} キー位置{p}: こちら「{x}」/ 比較先「{y}」")
        print(f"比較: 出る文字が違う位置 {diffs} 件")

    table = ck.table()
    if a.update:
        open(SNAPSHOT, "w", encoding="utf-8").write(table)
        print("文字表を更新しました:", os.path.relpath(SNAPSHOT, K.REPO))
    elif a.keymap == K.KEYMAP and a.layout == "jis":
        old = open(SNAPSHOT, encoding="utf-8").read() if os.path.exists(SNAPSHOT) else ""
        if old != table:
            ok = False
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print("::error title=文字表::キーマップで出る文字が承認済みの文字表と違います(ログに違いあり)")
            print("ERROR: キーマップで出る文字が、承認済みの文字表(tests/keymap_jis.txt)と違います。")
            print("       意図した変更なら文字表を作り直してください(--update)。違い:")
            sys.stdout.writelines(difflib.unified_diff(
                old.splitlines(True), table.splitlines(True), "承認済み", "今のキーマップ"))
        else:
            print("文字表: 承認済みの表と一致")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
