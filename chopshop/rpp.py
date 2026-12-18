"""Reaper .RPP files: a plain-text tree of `<CHUNK ...>` blocks and lines.

Everything is kept as text. A Chunk holds its header (the text after `<`)
and its children: Lines (raw text, no indentation) and nested Chunks. Lines
that Chopshop does not understand are never touched, so a project saved by
Reaper round-trips byte for byte unless a known value was changed.

    root = parse(text)
    root.find("TRACK")        # first child chunk called TRACK
    chunk.get("VOLPAN")       # the Line, or None
    chunk.set("VOLPAN", [1, 0])  # rewrite the first two tokens (if they differ)
    dump(root) -> text
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

INDENT = "  "


@dataclass
class Line:
    text: str  # raw, without indentation

    @property
    def key(self) -> str:
        return self.text.split(" ", 1)[0]

    def tokens(self) -> list[str]:
        return tokenize(self.text)


@dataclass
class Chunk:
    header: str  # text after '<', e.g. 'TRACK' or 'REAPER_PROJECT 0.1 "7.0" 0'
    children: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.header.split(" ", 1)[0]

    def header_tokens(self) -> list[str]:
        return tokenize(self.header)

    # -- children ----------------------------------------------------------
    def chunks(self, name: str | None = None) -> list[Chunk]:
        return [c for c in self.children if isinstance(c, Chunk) and (name is None or c.name == name)]

    def find(self, name: str) -> Chunk | None:
        for c in self.children:
            if isinstance(c, Chunk) and c.name == name:
                return c
        return None

    def lines(self) -> list[Line]:
        return [c for c in self.children if isinstance(c, Line)]

    def get(self, key: str) -> Line | None:
        for c in self.children:
            if isinstance(c, Line) and c.key == key:
                return c
        return None

    def values(self, key: str) -> list[str] | None:
        """The tokens after the key, or None when the line is absent."""
        line = self.get(key)
        return line.tokens()[1:] if line else None

    def floats(self, key: str, defaults: list[float]) -> list[float]:
        """The first len(defaults) values as floats, padded with defaults;
        a missing line or unparsable token falls back to the default."""
        vals = self.values(key) or []
        out = []
        for i, d in enumerate(defaults):
            try:
                out.append(float(vals[i]))
            except (IndexError, ValueError):
                out.append(d)
        return out

    def string(self, key: str, default: str = "") -> str:
        vals = self.values(key)
        return vals[0] if vals else default

    def set(self, key: str, values: list, defaults: list | None = None, after: str | None = None) -> None:
        """Rewrite the first len(values) tokens of the `key` line. The line is
        left alone when they already equal `values`; it is added when missing,
        unless the values equal `defaults` (Reaper omits default lines)."""
        line = self.get(key)
        if line is None:
            if defaults is not None and _same(values, defaults):
                return
            self.insert_line(Line(key + " " + " ".join(fmt(v) for v in values)), after)
            return
        toks = line.tokens()
        if _same(values, toks[1:1 + len(values)]):
            return
        rest = toks[1 + len(values):]
        line.text = " ".join([key] + [fmt(v) for v in values] + [quote(t) for t in rest])

    def remove(self, key: str) -> None:
        self.children = [c for c in self.children if not (isinstance(c, Line) and c.key == key)]

    def insert_line(self, line: Line, after: str | None = None) -> None:
        """Add a line: after the last line with key `after` when there is one,
        else before the first nested chunk (Reaper lists lines first)."""
        if after:
            for i in range(len(self.children) - 1, -1, -1):
                c = self.children[i]
                if isinstance(c, Line) and c.key == after:
                    self.children.insert(i + 1, line)
                    return
        for i, c in enumerate(self.children):
            if isinstance(c, Chunk):
                self.children.insert(i, line)
                return
        self.children.append(line)


def _same(values, toks) -> bool:
    if len(toks) < len(values):
        return False
    for v, t in zip(values, toks):
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            try:
                if not math.isclose(float(v), float(t), rel_tol=0, abs_tol=1e-9):
                    return False
            except ValueError:
                return False
        elif str(v) != str(t):
            return False
    return True


# -- tokens ------------------------------------------------------------------

def tokenize(text: str) -> list[str]:
    """Split a line the way Reaper does: spaces separate tokens; a token
    may be wrapped in double quotes, single quotes or backticks."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == " ":
            i += 1
            continue
        if c in "\"'`":
            j = text.find(c, i + 1)
            if j < 0:
                out.append(text[i + 1:])
                break
            out.append(text[i + 1:j])
            i = j + 1
            continue
        j = text.find(" ", i)
        if j < 0:
            out.append(text[i:])
            break
        out.append(text[i:j])
        i = j
    return out


def quote(s: str) -> str:
    """Quote a string token the way Reaper writes it."""
    if s == "":
        return '""'
    needs = any(ch in s for ch in " \"'`") or s[0] in "\"'`"
    if not needs:
        return s
    if '"' not in s:
        return f'"{s}"'
    if "'" not in s:
        return f"'{s}'"
    return f"`{s.replace('`', chr(39))}`"


def fmt(v) -> str:
    """Format a value as a token: ints plain, floats to 14 significant
    digits (Reaper writes `0`, `0.5`, `32.903225806452`), strings quoted."""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        s = f"{v:.14g}"
        if "e" in s:
            s = f"{v:.14f}".rstrip("0").rstrip(".")
        return s if s not in ("", "-0") else "0"
    return quote(str(v))


# -- parse / dump --------------------------------------------------------------

def parse(text: str) -> Chunk:
    """Parse RPP text into its root Chunk (usually REAPER_PROJECT)."""
    root = Chunk("")
    stack = [root]
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("<"):
            c = Chunk(s[1:])
            stack[-1].children.append(c)
            stack.append(c)
        elif s == ">":
            if len(stack) > 1:
                stack.pop()
        else:
            stack[-1].children.append(Line(s))
    # A file is one top-level chunk; return it directly when that is all there is.
    if len(root.children) == 1 and isinstance(root.children[0], Chunk):
        return root.children[0]
    return root


def dump(root: Chunk) -> str:
    out: list[str] = []
    _dump(root, 0, out)
    return "\n".join(out) + "\n"


def _dump(chunk: Chunk, depth: int, out: list[str]) -> None:
    pad = INDENT * depth
    if chunk.header:
        out.append(f"{pad}<{chunk.header}")
        inner = depth + 1
    else:
        inner = depth
    ipad = INDENT * inner
    for c in chunk.children:
        if isinstance(c, Chunk):
            _dump(c, inner, out)
        else:
            out.append(ipad + c.text)
    if chunk.header:
        out.append(f"{pad}>")


def load(path: str) -> Chunk:
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:
        return parse(fh.read())


def save(root: Chunk, path: str) -> None:
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="\n") as fh:
        fh.write(dump(root))
