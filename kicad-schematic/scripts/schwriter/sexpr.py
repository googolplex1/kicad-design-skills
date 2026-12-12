"""Read and write the S-expressions of KiCad's schematic and symbol library files.

A list is a node, an ``Atom`` an unquoted token such as ``yes``, ``input`` or
``1.27``, and a plain ``str`` a quoted string, except as a list's first token,
which is always a bare keyword. Numbers stay atoms as read, so that copied
library symbols keep their exact values.
"""

from __future__ import annotations

from collections.abc import Iterator
import re
from typing import TypeAlias

Node: TypeAlias = "list[Node] | str"
TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.DOTALL)
ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", '"': '"', "r": "\r"}


class Atom(str):
    """An unquoted token."""

    __slots__ = ()


def number(value: float) -> Atom:
    """Return a number as KiCad writes it: at most four decimals, no trailing zeros."""
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return Atom("0" if text in ("-0", "") else text)


def parse(text: str) -> list[Node]:
    """Return the first S-expression in a text.

    Raises
    ------
    ValueError
        If the text is not one complete S-expression.
    """
    stack: list[list[Node]] = []
    position = 0
    root: list[Node] | None = None
    while root is None:
        match = TOKEN.match(text, position)
        if match is None:
            raise ValueError(f"unexpected text at character {position}")
        position = match.end()
        opened, closed, quoted, atom = match.groups()
        if opened:
            stack.append([])
        elif closed:
            if not stack:
                raise ValueError(f"unbalanced ')' at character {position}")
            done = stack.pop()
            if stack:
                stack[-1].append(done)
            else:
                root = done
        elif not stack:
            raise ValueError("text before the first '('")
        elif quoted is not None:
            stack[-1].append(re.sub(r"\\(.)", lambda m: ESCAPES.get(m.group(1), m.group(1)), quoted))
        else:
            stack[-1].append(Atom(atom))
    return root


def quote(text: str) -> str:
    """Return a string as a quoted token."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "")
    return f'"{escaped}"'


def dump(node: Node, depth: int = 0) -> str:
    """Return a node as text, one nested list per line, indented by tabs as KiCad writes it."""
    if not isinstance(node, list):
        return node if isinstance(node, Atom) else quote(node)
    first = next((i for i, item in enumerate(node) if isinstance(item, list)), len(node))
    # A list's first token is always a keyword, written bare even when built as a plain string.
    head = "(" + " ".join(str(item) if i == 0 else dump(item) for i, item in enumerate(node[:first]))
    if first == len(node):
        return head + ")"
    lines = [head] + ["\t" * (depth + 1) + dump(item, depth + 1) for item in node[first:]]
    return "\n".join(lines) + "\n" + "\t" * depth + ")"


def children(node: list[Node], name: str) -> Iterator[list[Node]]:
    """Yield the child lists of a node whose first token is ``name``."""
    for item in node:
        if isinstance(item, list) and item and item[0] == name:
            yield item


def child(node: list[Node], name: str) -> list[Node] | None:
    """Return the first child list named ``name``, or None."""
    return next(children(node, name), None)


def value(node: list[Node], name: str, index: int = 1) -> str | None:
    """Return a token of the first child named ``name``, or None."""
    found = child(node, name)
    item = found[index] if found is not None and len(found) > index else None
    return item if isinstance(item, str) else None


def real(item: Node) -> float:
    """Return a numeric token as a float.

    Raises
    ------
    ValueError
        If the item is a list or not a number.
    """
    if isinstance(item, list):
        raise ValueError(f"expected a number, found a list {item[:2]}")
    return float(item)
