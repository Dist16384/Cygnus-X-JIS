"""Cygnus-X のキーマップを読み取る共通部品。

- config/Cygnus_X.keymap からレイヤーとキー割り当てを読む
- Cygnus_X.dtsi からキー位置(0〜74)とマトリクス(行・列)の対応を読む
- キー名(Q, LS(N6) など)を ZMK のヘッダーで数値に直す
- 数値を「JIS 配列 / US 配列のパソコンで出る文字」に直す
"""

import os
import re
import subprocess
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYMAP = os.path.join(REPO, "config", "Cygnus_X.keymap")
DTSI = os.path.join(REPO, "config", "boards", "shields", "cygnus_x", "Cygnus_X.dtsi")
R_OVERLAY = os.path.join(REPO, "config", "boards", "shields", "cygnus_x", "Cygnus_X_R.overlay")


def find_zmk_include():
    """ZMK と Zephyr のヘッダーの場所を探す(CI では west の作業場所の zmk/ と zephyr/)。"""
    cands = []
    if os.environ.get("ZMK_APP"):
        cands.append((os.environ["ZMK_APP"], os.environ.get("ZEPHYR_BASE", "")))
    for top in (REPO, os.path.dirname(REPO)):
        cands.append((os.path.join(top, "zmk", "app"), os.path.join(top, "zephyr")))
    for app, zephyr in cands:
        if os.path.isfile(os.path.join(app, "include", "dt-bindings", "zmk", "keys.h")):
            return app, zephyr
    raise SystemExit("ZMK のソースが見つかりません。ZMK_APP と ZEPHYR_BASE を指定してください。")


def strip_comments(text):
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _block(text, start):
    """text[start] が '{' のとき、対応する '}' までの中身を返す。"""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i
    raise ValueError("括弧の対応が取れません")


def split_bindings(s):
    """'&kp Q &lt 1 SPACE' → [['kp','Q'], ['lt','1','SPACE']]"""
    out = []
    for part in s.split("&")[1:]:
        toks = _tokenize(part.strip())
        if toks:
            out.append(toks)
    return out


def _tokenize(s):
    toks, cur, depth = [], "", 0
    for ch in s:
        if ch.isspace() and depth == 0:
            if cur:
                toks.append(cur)
                cur = ""
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        cur += ch
    if cur:
        toks.append(cur)
    return toks


class Keymap:
    def __init__(self, path=KEYMAP):
        self.path = path
        raw = open(path, encoding="utf-8").read()
        self.raw = raw
        text = strip_comments(raw)
        self.defines = dict(re.findall(r"^\s*#define\s+(\w+)\s+(\S+)\s*$", text, flags=re.M))
        self.layers = []  # [(name, [binding tokens...])]
        m = re.search(r"compatible\s*=\s*\"zmk,keymap\"", text)
        if not m:
            raise SystemExit("keymap ノードが見つかりません")
        kstart = text.rfind("{", 0, m.start())
        body, _ = _block(text, kstart)
        pos = 0
        for nm in re.finditer(r"([\w-]+)\s*\{", body):
            if nm.start() < pos:
                continue
            inner, end = _block(body, nm.end() - 1)
            pos = end
            b = re.search(r"(?<![\w-])bindings\s*=\s*<(.*?)>\s*;", inner, flags=re.S)
            if b:
                self.layers.append((nm.group(1), split_bindings(b.group(1))))
        # コンボ
        self.combos = []
        cm = re.search(r"compatible\s*=\s*\"zmk,combos\"", text)
        if cm:
            cstart = text.rfind("{", 0, cm.start())
            cbody, _ = _block(text, cstart)
            for nm in re.finditer(r"([\w-]+)\s*\{", cbody):
                inner, _ = _block(cbody, nm.end() - 1)
                b = re.search(r"bindings\s*=\s*<(.*?)>", inner, flags=re.S)
                k = re.search(r"key-positions\s*=\s*<(.*?)>", inner, flags=re.S)
                lay = re.search(r"layers\s*=\s*<(.*?)>", inner, flags=re.S)
                self.combos.append({
                    "name": nm.group(1),
                    "bindings": split_bindings(b.group(1)) if b else [],
                    "positions": [int(x) for x in k.group(1).split()] if k else [],
                    "layers": [int(x) for x in lay.group(1).split()] if lay else None,
                })
        # キーマップの中で自作したビヘイビア・マクロ
        self.custom = {}
        for lab, node in re.findall(r"(\w+)\s*:\s*([\w-]+)\s*\{", text):
            seg = text[text.find(lab + ":"):]
            c = re.search(r"compatible\s*=\s*\"([^\"]+)\"", seg)
            self.custom[lab] = c.group(1) if c else ""

    def layer_index(self, s):
        s = self.defines.get(s, s)
        return int(s)


class Transform:
    """キー位置 → (行, 列)。Cygnus_X.dtsi の default_transform をそのまま使う。"""

    def __init__(self, path=DTSI):
        text = strip_comments(open(path, encoding="utf-8").read())
        m = re.search(r"default_transform\s*:\s*[\w-]+\s*\{", text)
        body, _ = _block(text, m.end() - 1)
        self.block = "default_transform: keymap_transform_0 {" + body + "};"
        self.rows = int(re.search(r"rows\s*=\s*<(\d+)>", body).group(1))
        self.cols = int(re.search(r"columns\s*=\s*<(\d+)>", body).group(1))
        mp = re.search(r"map\s*=\s*<(.*?)>", body, flags=re.S).group(1)
        self.rc = [(int(r), int(c)) for r, c in re.findall(r"RC\(\s*(\d+)\s*,\s*(\d+)\s*\)", mp)]
        # 段ごとの区切り(行の切れ目)を map の改行から取る
        self.row_lengths = [len(re.findall(r"RC\(", line)) for line in mp.strip().splitlines()
                            if "RC(" in line]
        pl = re.search(r"keys\s*(?://[^\n]*)?\s*=(.*?);", text, flags=re.S)
        self.physical_count = len(re.findall(r"&key_physical_attrs", pl.group(1))) if pl else None


def resolve_values(exprs, keymap_defines=None):
    """キー名の式(例: 'LS(N6)')を ZMK のヘッダーで数値にする。"""
    app, zephyr = find_zmk_include()
    uniq = sorted(set(exprs))
    src = ["#include <dt-bindings/zmk/keys.h>", "#include <dt-bindings/zmk/pointing.h>",
           "#include <dt-bindings/zmk/bt.h>"]
    for k, v in (keymap_defines or {}).items():
        src.append(f"#define {k} {v}")
    for i, e in enumerate(uniq):
        src.append(f"@@{i}@@ {e}")
    with tempfile.NamedTemporaryFile("w", suffix=".h", delete=False) as f:
        f.write("\n".join(src) + "\n")
        fn = f.name
    incs = ["-I", os.path.join(app, "include")]
    if zephyr:
        incs += ["-I", os.path.join(zephyr, "include")]
    out = subprocess.run(["gcc", "-E", "-P", "-x", "c", "-nostdinc", *incs, fn],
                         capture_output=True, text=True)
    os.unlink(fn)
    if out.returncode != 0:
        raise SystemExit("キー名の変換に失敗しました:\n" + out.stderr)
    vals = {}
    for line in out.stdout.splitlines():
        m = re.match(r"@@(\d+)@@\s*(.*)$", line)
        if not m:
            continue
        e = uniq[int(m.group(1))]
        try:
            expr = re.sub(r"\b(0[xX][0-9a-fA-F]+|\d+)[uUlL]+\b", r"\1", m.group(2))
            vals[e] = int(eval(expr, {"__builtins__": {}}, {}))
        except Exception:
            vals[e] = None  # 数値にならない名前
    return vals


def split_value(v):
    """ZMK の値 → (使用ページ, キーコード, 付随する修飾キー)"""
    return (v >> 16) & 0xFF, v & 0xFFFF, (v >> 24) & 0xFF


# ---------------------------------------------------------------- 文字表
_LET = {0x04 + i: chr(ord("a") + i) for i in range(26)}
_US = {0x1E: "1!", 0x1F: "2@", 0x20: "3#", 0x21: "4$", 0x22: "5%", 0x23: "6^", 0x24: "7&",
       0x25: "8*", 0x26: "9(", 0x27: "0)", 0x2D: "-_", 0x2E: "=+", 0x2F: "[{", 0x30: "]}",
       0x31: "\\|", 0x32: "#~", 0x33: ";:", 0x34: "'\"", 0x35: "`~", 0x36: ",<", 0x37: ".>",
       0x38: "/?", 0x87: "\\_", 0x89: "\\|"}
_JIS = {0x1E: "1!", 0x1F: "2\"", 0x20: "3#", 0x21: "4$", 0x22: "5%", 0x23: "6&", 0x24: "7'",
        0x25: "8(", 0x26: "9)", 0x27: "0", 0x2D: "-=", 0x2E: "^~", 0x2F: "@`", 0x30: "[{",
        0x31: "]}", 0x32: "]}", 0x33: ";+", 0x34: ":*", 0x36: ",<", 0x37: ".>", 0x38: "/?",
        0x87: "\\_", 0x89: "¥|"}
_NAMES = {0x28: "Enter", 0x29: "Esc", 0x2A: "BS", 0x2B: "Tab", 0x2C: "Space", 0x39: "Caps",
          0x46: "PrtSc", 0x47: "ScrLk", 0x48: "Pause", 0x49: "Ins", 0x4A: "Home", 0x4B: "PgUp",
          0x4C: "Del", 0x4D: "End", 0x4E: "PgDn", 0x4F: "→", 0x50: "←", 0x51: "↓", 0x52: "↑",
          0x53: "NumLk", 0x54: "KP/", 0x55: "KP*", 0x56: "KP-", 0x57: "KP+", 0x58: "KPEnter",
          0x63: "KP.", 0x65: "App", 0x88: "かな", 0x8A: "変換", 0x8B: "無変換",
          0x90: "LANG1", 0x91: "LANG2", 0xE0: "Ctrl", 0xE1: "Shift", 0xE2: "Alt", 0xE3: "Win",
          0xE4: "RCtrl", 0xE5: "RShift", 0xE6: "RAlt", 0xE7: "RWin"}
for _i in range(12):
    _NAMES[0x3A + _i] = f"F{_i + 1}"
for _i in range(12):
    _NAMES[0x68 + _i] = f"F{_i + 13}"
for _i, _d in enumerate("1234567890"):
    _NAMES[0x59 + _i] = "KP" + _d
_CONSUMER = {0xE2: "Mute", 0xE9: "Vol+", 0xEA: "Vol-", 0xCD: "Play", 0xB5: "Next", 0xB6: "Prev"}
_MODS = [(0x01, "Ctrl"), (0x02, "Shift"), (0x04, "Alt"), (0x08, "Win"),
         (0x10, "RCtrl"), (0x20, "RShift"), (0x40, "RAlt"), (0x80, "RWin")]


def key_text(v, layout="jis"):
    """数値 → そのパソコンで出る文字(文字にならないキーは名前)"""
    if v is None:
        return "?"
    page, code, mods = split_value(v)
    if page == 0x0C:
        return _CONSUMER.get(code, f"消費者0x{code:02X}")
    if page != 0x07:
        return f"0x{v:X}"
    table = _JIS if layout == "jis" else _US
    shift = bool(mods & 0x22)
    rest = mods & ~0x22
    if code in _LET:
        ch = _LET[code].upper() if shift else _LET[code]
        shift = False
    elif code in table:
        pair = table[code]
        if shift and len(pair) > 1:
            ch, shift = pair[1], False
        else:
            ch = pair[0]
    elif layout == "jis" and code == 0x35:
        ch = "半/全"
    else:
        ch = _NAMES.get(code, f"0x{code:02X}")
    pre = [n for b, n in _MODS if rest & b]
    if shift:
        pre.append("Shift")
    return "+".join(pre + [ch])
