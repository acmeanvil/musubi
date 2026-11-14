"""KiCad's S-expression files: parse to nested lists, write back in KiCad's layout.

Atoms keep their kind: a bare token (`yes`, `1.27`, `passive`) is a `Sym`, a quoted
token is a plain `str`. Numbers stay as their text so values round-trip exactly;
`num()` reads one.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Union

from musubi.errors import MusubiError


class Sym(str):
    """A bare (unquoted) atom."""

    __slots__ = ()

    def __repr__(self) -> str:
        return f"Sym({str.__repr__(self)})"


Node = Union[list, str]


def parse(text: str) -> list:
    """Parse one top-level expression."""
    stack: list[list] = []
    top: list | None = None
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(":
            stack.append([])
            i += 1
        elif c == ")":
            if not stack:
                raise MusubiError(f"unbalanced ')' at offset {i}", code="parse_error")
            done = stack.pop()
            if stack:
                stack[-1].append(done)
            else:
                top = done
                break
            i += 1
        elif c == '"':
            j = i + 1
            out = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    out.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                    j += 2
                else:
                    out.append(text[j])
                    j += 1
            if not stack:
                raise MusubiError("string outside an expression", code="parse_error")
            stack[-1].append("".join(out))
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n()"':
                j += 1
            if not stack:
                raise MusubiError("atom outside an expression", code="parse_error")
            stack[-1].append(Sym(text[i:j]))
            i = j
    if top is None:
        raise MusubiError("no complete expression found", code="parse_error")
    return top


def _atom(a: str) -> str:
    if isinstance(a, Sym):
        return str(a)
    escaped = a.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def dumps(node: list, indent: int = 0) -> str:
    """Write in KiCad's style: lists holding lists open a tab-indented block."""
    tabs = "\t" * indent
    if not any(isinstance(x, list) for x in node):
        return tabs + "(" + " ".join(_atom(x) for x in node) + ")"
    head = []
    rest_at = 0
    for k, x in enumerate(node):
        if isinstance(x, list):
            rest_at = k
            break
        head.append(_atom(x))
    lines = [tabs + "(" + " ".join(head)]
    for x in node[rest_at:]:
        if isinstance(x, list):
            lines.append(dumps(x, indent + 1))
        else:
            lines.append("\t" * (indent + 1) + _atom(x))
    lines.append(tabs + ")")
    return "\n".join(lines)


# --- helpers for walking trees --------------------------------------------------


def tag(node: Node) -> str | None:
    return str(node[0]) if isinstance(node, list) and node else None


def children(node: list, name: str | None = None) -> Iterator[list]:
    for x in node[1:]:
        if isinstance(x, list) and (name is None or tag(x) == name):
            yield x


def child(node: list, name: str) -> list | None:
    return next(children(node, name), None)


def value(node: list, name: str, default=None):
    """The first atom after the head of child `name`: `(name value ...)`."""
    c = child(node, name)
    return c[1] if c is not None and len(c) > 1 else default


def num(x) -> float:
    return float(x)


def fmt(x: float) -> Sym:
    """A number as KiCad writes it: no trailing zeros, at most 6 decimals."""
    text = f"{x:.6f}".rstrip("0").rstrip(".")
    return Sym("0" if text in ("-0", "") else text)


def find_all(node: list, name: str) -> Iterator[list]:
    """Every descendant list headed `name`, depth first."""
    for x in node[1:]:
        if isinstance(x, list):
            if tag(x) == name:
                yield x
            yield from find_all(x, name)
