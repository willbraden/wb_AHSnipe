"""Read WoW SavedVariables files (Lua table assignments) without a Lua runtime.

  load(path) -> {global name: value}

Handles what the game writes: tables with [number] / ["string"] / name keys,
strings with escapes, numbers (including hex, inf, nan), true, false, nil, and
-- comments. Tables whose keys are exactly 1..n come back as lists; others as dicts.
Standard library only, so it runs on the Steam Deck and a plain Windows Python.
"""
import re

_TOKEN = re.compile(r'''
    (?P<ws>\s+|--\[\[.*?\]\]|--[^\n]*)
  | (?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
  | (?P<long>\[(?P<eq>=*)\[.*?\](?P=eq)\])
  | (?P<num>-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?))
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>[{}\[\]=,;-])
''', re.S | re.X)

_ESC = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
        "\\": "\\", '"': '"', "'": "'", "\n": "\n"}


def _unescape(s):
    out, i = [], 0
    while i < len(s):
        ch = s[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        nxt = s[i] if i < len(s) else ""
        if nxt.isdigit():
            m = re.match(r"\d{1,3}", s[i:])
            out.append(chr(int(m.group(0))))
            i += len(m.group(0))
        elif nxt == "x":
            out.append(chr(int(s[i + 1:i + 3], 16)))
            i += 3
        elif nxt == "z":
            i += 1
            while i < len(s) and s[i].isspace():
                i += 1
        else:
            out.append(_ESC.get(nxt, nxt))
            i += 1
    return "".join(out)


def _tokens(text):
    pos, n = 0, len(text)
    out = []
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m:
            raise ValueError(f"can't read Lua at {pos}: {text[pos:pos + 40]!r}")
        pos = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        if kind == "eq":
            kind = "long"
        out.append((kind, m.group(0)))
    return out


class _Parser:
    def __init__(self, tokens):
        self.t = tokens
        self.i = 0

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else (None, None)

    def take(self):
        tok = self.t[self.i]
        self.i += 1
        return tok

    def expect(self, val):
        kind, v = self.take()
        if v != val:
            raise ValueError(f"expected {val!r}, got {v!r}")

    def value(self):
        kind, v = self.take()
        if kind == "str":
            return _unescape(v[1:-1])
        if kind == "long":
            body = re.match(r"\[(=*)\[(.*)\]\1\]", v, re.S).group(2)
            return body[1:] if body.startswith("\n") else body
        if kind == "num":
            if v.lower().startswith(("0x", "-0x")):
                return int(v, 16)
            return float(v) if any(c in v for c in ".eE") else int(v)
        if kind == "name":
            if v == "true":
                return True
            if v == "false":
                return False
            if v == "nil":
                return None
            if v in ("inf", "huge"):
                return float("inf")
            raise ValueError(f"unexpected name {v!r}")
        if v == "-":  # -inf, written as - inf by some serializers
            x = self.value()
            return -x
        if v == "{":
            return self.table()
        raise ValueError(f"unexpected {v!r}")

    def table(self):
        d, n = {}, 0
        while True:
            kind, v = self.peek()
            if v == "}":
                self.take()
                break
            if v == "[":
                self.take()
                k = self.value()
                self.expect("]")
                self.expect("=")
                d[k] = self.value()
            elif kind == "name" and self.peek(1)[1] == "=":
                self.take()
                self.take()
                d[v] = self.value()
            else:
                n += 1
                d[n] = self.value()
            kind, v = self.peek()
            if v in (",", ";"):
                self.take()
        d = {k: x for k, x in d.items() if x is not None}
        ints = d and all(isinstance(k, int) and not isinstance(k, bool) for k in d)
        if ints and sorted(d) == list(range(1, len(d) + 1)):
            return [d[k] for k in range(1, len(d) + 1)]
        if isinstance(d, dict):
            # float keys that are whole numbers are integer keys in Lua
            d = {(int(k) if isinstance(k, float) and k.is_integer() else k): x for k, x in d.items()}
        return d


def loads(text):
    """{global name: value} for every `name = value` in the text."""
    p = _Parser(_tokens(text))
    out = {}
    while p.peek()[0] is not None:
        kind, name = p.take()
        if kind != "name" or p.peek()[1] != "=":
            raise ValueError(f"expected an assignment, got {name!r}")
        p.take()
        out[name] = p.value()
    return out


def load(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return loads(fh.read())
