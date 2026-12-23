#!/usr/bin/env python3
"""ZMK をパソコン上の仮想ボード(native_posix_64)で動かして、キーを押したときに
本当に出るキーを確かめる。実機の配線・無線・トラックボールは使わない。

テストは2種類:
  1) 自動生成: 各レイヤーのキーを全部1回ずつ押し、キーマップどおりのキーが出るか
  2) 手書き: tests/sim/*.txt に書いた操作(長押し・素早い打鍵など)の結果

tests/sim/*.txt の書き方(1行に1つ。「## 」で始まる行がテストの名前、「# 」から後はメモ):
  press  キー        押す
  release キー       離す
  tap    キー        押してすぐ離す
  wait   ミリ秒      待つ
  expect 出るキー…   ここまでに出るはずのキー(並べて書く)
キーは「レイヤー0で書いてある名前」(Q, SPACE, ESC …)か「#キー位置」で指定する。
同じ名前が2か所にあるとき(B, N, ENTER, LCTRL)は #番号 を使う。
出るキーは ZMK の名前(F1, N1, LS(N6), MB1 …)。+X は押されたまま、-X は離された、だけを表す。

使い方: python3 tests/run_sim.py [-k 名前の一部] [-j 並列数]
必要なもの: west、ZMK と Zephyr のソース(CI では自動で用意される)
"""

import argparse
import concurrent.futures as cf
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import keymaplib as K  # noqa: E402
from check_keymap import Checker  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SIMPLE = {"kp", "mt", "lt", "mkp"}  # 1回押せば1つキーが出るもの
TAP_MS, GAP_MS, HOLD_MS = 30, 30, 300


class Case:
    def __init__(self, name, steps, expect, note=""):
        self.name, self.steps, self.expect, self.note = name, steps, expect, note


class Env:
    def __init__(self):
        self.km = K.Keymap()
        self.tf = K.Transform()
        self.ck = Checker(self.km, self.tf)
        self.layer0 = self.km.layers[0][1]

    # ----- キー位置の指定を解決
    def pos(self, spec):
        if spec.startswith("#"):
            p = int(spec[1:])
            if not 0 <= p < len(self.tf.rc):
                raise ValueError(f"キー位置 {spec} はありません")
            return p
        hits = [p for p, b in enumerate(self.layer0)
                if spec.upper() in {b[-1].upper(), self.ck.label(b).upper()}]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise ValueError(f"レイヤー0に「{spec}」というキーが見つかりません")
        raise ValueError(f"「{spec}」は {hits} の{len(hits)}か所にあります。#番号で指定してください")

    # ----- 出るキーの表現
    def expect_items(self, tokens):
        names = [t.lstrip("+-") for t in tokens if not re.fullmatch(r"[+-]?MB[1-5]", t)]
        vals = K.resolve_values(names, self.km.defines)
        out = []
        for t in tokens:
            mode = t[0] if t[0] in "+-" else ""
            n = t.lstrip("+-")
            m = re.fullmatch(r"MB([1-5])", n)
            if m:
                item = ("mouse", int(m.group(1)))
            else:
                v = vals.get(n)
                if v is None:
                    raise ValueError(f"出るキー「{n}」が分かりません")
                item = ("key",) + K.split_value(v)
            if mode in ("", "+"):
                out.append(("押", item))
            if mode in ("", "-"):
                out.append(("離", item))
        return out

    def item_of_binding(self, b):
        """1回押したときに出るもの(なければ None)"""
        if b[0] == "kp":
            v = self.ck.vals.get(b[1])
        elif b[0] in ("lt", "mt"):
            v = self.ck.vals.get(b[2])
        elif b[0] == "mkp":
            v = self.ck.vals.get(b[1])
            return ("mouse", v.bit_length()) if v else None
        else:
            return None
        return ("key",) + K.split_value(v) if v is not None else None

    def show(self, item):
        if item[0] == "mouse":
            return f"MB{item[1]}"
        _, page, code, mods = item
        return K.key_text((mods << 24) | (page << 16) | code, "jis")

    # ----- 自動生成のテスト
    def auto_cases(self):
        cases = []
        steps, exp = [], []
        for p, b in enumerate(self.layer0):
            it = self.item_of_binding(b)
            if it is None:
                continue
            steps += [("press", p, TAP_MS), ("release", p, GAP_MS)]
            exp += [("押", it), ("離", it)]
        cases.append(Case("自動: レイヤー0の全キー", steps, exp))
        holders = {}
        for p, b in enumerate(self.layer0):
            if b[0] in ("mo", "lt"):
                holders.setdefault(self.km.layer_index(b[1]), p)
        for li, hp in sorted(holders.items()):
            steps, exp = [("press", hp, HOLD_MS)], []
            for p, b in enumerate(self.km.layers[li][1]):
                if p == hp or b[0] not in SIMPLE:
                    continue
                it = self.item_of_binding(b)
                if it is None:
                    continue
                steps += [("press", p, TAP_MS), ("release", p, GAP_MS)]
                exp += [("押", it), ("離", it)]
            steps.append(("release", hp, GAP_MS))
            if len(steps) > 2:
                cases.append(Case(f"自動: キー位置{hp}を長押ししたレイヤー{li}({self.km.layers[li][0]})の全キー",
                                  steps, exp))
        return cases

    # ----- 手書きのテスト
    def file_cases(self, path):
        cases, cur, note = [], None, []
        steps, exp = [], []
        base = os.path.splitext(os.path.basename(path))[0]
        for ln, line in enumerate(open(path, encoding="utf-8"), 1):
            if line.lstrip().startswith("## "):
                if cur is not None or steps:
                    cases.append(Case(f"{base}: {cur or ''}", steps, exp))
                cur, steps, exp = line.lstrip("# ").strip(), [], []
                continue
            text = re.split(r"(?:^|\s)#(?:\s|$)", line)[0].strip()
            if not text:
                continue
            w = text.split()
            try:
                if w[0] in ("press", "release", "tap"):
                    p = self.pos(w[1])
                    if w[0] == "tap":
                        steps += [("press", p, TAP_MS), ("release", p, GAP_MS)]
                    else:
                        steps.append((w[0], p, GAP_MS))
                elif w[0] == "wait":
                    if not steps:
                        raise ValueError("wait の前に操作がありません")
                    a, p, ms = steps[-1]
                    steps[-1] = (a, p, ms + int(w[1]))
                elif w[0] == "expect":
                    exp += self.expect_items(w[1:])
                else:
                    raise ValueError(f"分からない命令 {w[0]}")
            except (ValueError, IndexError) as e:
                raise SystemExit(f"{os.path.relpath(path, K.REPO)}:{ln}: {e}")
        if steps:
            cases.append(Case(f"{base}: {cur or ''}", steps, exp))
        return cases

    # ----- 実行
    def keymap_file(self, case):
        ev = []
        for a, p, ms in case.steps:
            r, c = self.tf.rc[p]
            ev.append(f"ZMK_MOCK_{'PRESS' if a == 'press' else 'RELEASE'}({r},{c},{ms})")
        # 最後に十分待って、長押し判定などを終わらせる
        r, c = self.tf.rc[case.steps[-1][1]]
        return (f'#include <dt-bindings/zmk/matrix_transform.h>\n'
                f'#include <dt-bindings/zmk/kscan_mock.h>\n'
                f'#include "{K.KEYMAP}"\n'
                f'/ {{\n    chosen {{ zmk,matrix-transform = &default_transform; }};\n'
                f'    {self.tf.block}\n}};\n'
                f'&kscan {{\n    rows = <{self.tf.rows}>;\n    columns = <{self.tf.cols}>;\n'
                f'    events = <\n        ' + "\n        ".join(ev) + '\n    >;\n};\n')


LOG_KEY = re.compile(r"hid_listener_keycode_(pressed|released): usage_page 0x([0-9A-Fa-f]+) "
                     r"keycode 0x([0-9A-Fa-f]+) implicit_mods 0x([0-9A-Fa-f]+)")
LOG_MB_P = re.compile(r"zmk_hid_mouse_button_press: Button (\d+) count")
LOG_MB_R = re.compile(r"zmk_hid_mouse_button_release: Button (\d+) released")


def parse_log(text):
    out = []
    for line in text.splitlines():
        m = LOG_KEY.search(line)
        if m:
            out.append(("押" if m.group(1) == "pressed" else "離",
                        ("key", int(m.group(2), 16), int(m.group(3), 16), int(m.group(4), 16))))
            continue
        m = LOG_MB_P.search(line)
        if m:
            out.append(("押", ("mouse", int(m.group(1)) + 1)))
            continue
        m = LOG_MB_R.search(line)
        if m:
            out.append(("離", ("mouse", int(m.group(1)) + 1)))
    return out


def run_case(env, case, idx, workdir, zmk_app):
    cfg = os.path.join(workdir, f"cfg{idx}")
    bld = os.path.join(workdir, f"build{idx}")
    os.makedirs(cfg, exist_ok=True)
    open(os.path.join(cfg, "native_posix_64.keymap"), "w", encoding="utf-8").write(env.keymap_file(case))
    open(os.path.join(cfg, "native_posix_64.conf"), "w").write("CONFIG_ZMK_POINTING=y\n")
    r = subprocess.run(["west", "build", "-s", zmk_app, "-d", bld, "-b", "native_posix_64", "-p",
                        "--", "-DCONFIG_ASSERT=y", f"-DZMK_CONFIG={cfg}"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        tail = "\n".join((r.stdout + r.stderr).splitlines()[-25:])
        return case, None, "ビルドできませんでした:\n" + tail
    r = subprocess.run([os.path.join(bld, "zephyr", "zmk.exe")], capture_output=True, text=True,
                       timeout=120)
    open(os.path.join(cfg, "zmk.log"), "w").write(r.stdout + r.stderr)
    return case, parse_log(r.stdout + r.stderr), None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-k", help="名前にこの文字を含むテストだけ")
    ap.add_argument("-j", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--keep", help="作業フォルダを残す場所")
    a = ap.parse_args()

    zmk_app, zephyr = K.find_zmk_include()
    os.environ.setdefault("ZEPHYR_BASE", zephyr)
    os.environ.setdefault("ZEPHYR_TOOLCHAIN_VARIANT", "host")
    env = Env()
    cases = env.auto_cases()
    for f in sorted(glob.glob(os.path.join(HERE, "sim", "*.txt"))):
        cases += env.file_cases(f)
    if a.k:
        cases = [c for c in cases if a.k in c.name]
    workdir = a.keep or tempfile.mkdtemp(prefix="zmk-sim-")
    os.makedirs(workdir, exist_ok=True)

    failed = 0
    with cf.ThreadPoolExecutor(max_workers=a.j) as ex:
        futs = [ex.submit(run_case, env, c, i, workdir, zmk_app) for i, c in enumerate(cases)]
        for fu in futs:
            case, got, err = fu.result()
            if err:
                failed += 1
                print(f"FAIL  {case.name}\n      {err}")
                if os.environ.get("GITHUB_ACTIONS") == "true":
                    print(f"::error title=シミュレーション::{case.name} はビルドできませんでした")
                continue
            if got == case.expect:
                print(f"PASS  {case.name}({len(got)}件の出力が期待どおり)")
                continue
            failed += 1
            print(f"FAIL  {case.name}")
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print(f"::error title=シミュレーション::{case.name}")
            n = max(len(got), len(case.expect))
            for i in range(n):
                e = case.expect[i] if i < len(case.expect) else None
                g = got[i] if i < len(got) else None
                fmt = lambda x: f"{x[0]} {env.show(x[1])}" if x else "(なし)"  # noqa: E731
                mark = "  " if e == g else "≠ "
                print(f"      {mark}{i + 1:3d}. 期待: {fmt(e):24s} 実際: {fmt(g)}")
    print(f"\nシミュレーション: {len(cases)} 件中 {len(cases) - failed} 件成功、{failed} 件失敗")
    if not a.keep:
        shutil.rmtree(workdir, ignore_errors=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
