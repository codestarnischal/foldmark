"""A small reader for the Terraform files in ``infra/terraform`` (HCL native syntax).

It reads structure, not meaning: blocks with their labels, attributes with the raw text of their
expressions, nested blocks, and line numbers; comments are skipped. ``literal`` evaluates the
simple expressions (strings without interpolation, numbers, booleans, null and lists of those);
everything else stays text. ``references`` lists the ``var.``, ``local.``, ``module.``,
``data.`` and resource references in an expression, ignoring text inside string literals.

It exists because the build environment that wrote the infrastructure could not execute
Terraform. ``terraform validate`` and ``terraform plan`` remain the authority
(``infra/scripts/plan_offline.sh``); this reader lets the repository's own tests check the
configuration on every run without them.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
HEREDOC = re.compile(r"<<(-?)([A-Za-z_][A-Za-z0-9_]*)[ \t]*\r?\n")
NAMED_REF = re.compile(
    r"(?<![\w.\-])(var|local|module|data)\.([A-Za-z_][\w-]*)"
    r"(?:\[[^\]]*\])?(?:\.([A-Za-z_][\w-]*))?"
)
RESOURCE_REF = re.compile(r"(?<![\w.\-])(aws_[a-z0-9_]+)\.([A-Za-z_][\w-]*)")
META_REF = re.compile(r"(?<![\w.\-])(count\.index|each\.(?:key|value))\b")


class HclError(ValueError):
    pass


class _Unknown:
    def __repr__(self) -> str:
        return "UNKNOWN"


UNKNOWN = _Unknown()


@dataclass
class Block:
    type: str
    labels: tuple[str, ...]
    attrs: dict[str, str]
    blocks: list[Block]
    file: str
    line: int
    attr_lines: dict[str, int] = field(default_factory=dict)

    def children(self, block_type: str) -> list[Block]:
        return [b for b in self.blocks if b.type == block_type]

    def child(self, block_type: str) -> Block | None:
        found = self.children(block_type)
        return found[0] if found else None

    def walk(self) -> Iterator[Block]:
        yield self
        for b in self.blocks:
            yield from b.walk()

    def value(self, name: str) -> object:
        """The literal value of an attribute, ``UNKNOWN`` for any other expression, or None."""
        return literal(self.attrs[name]) if name in self.attrs else None

    def where(self, name: str | None = None) -> str:
        line = self.attr_lines.get(name, self.line) if name else self.line
        return f"{self.file}:{line}"

    @property
    def address(self) -> str:
        return ".".join((self.type, *self.labels))


class _Reader:
    def __init__(self, text: str, file: str) -> None:
        self.s = text
        self.i = 0
        self.file = file

    def line(self) -> int:
        return self.s.count("\n", 0, self.i) + 1

    def error(self, message: str) -> HclError:
        return HclError(f"{self.file}:{self.line()}: {message}")

    def skip(self, newlines: bool) -> None:
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c in " \t\r" or (newlines and c == "\n"):
                self.i += 1
            elif c == "#" or s.startswith("//", self.i):
                end = s.find("\n", self.i)
                self.i = len(s) if end < 0 else end
            elif s.startswith("/*", self.i):
                end = s.find("*/", self.i + 2)
                if end < 0:
                    raise self.error("unterminated comment")
                self.i = end + 2
            else:
                return

    def body(self, closing: bool) -> tuple[dict[str, str], dict[str, int], list[Block]]:
        attrs: dict[str, str] = {}
        lines: dict[str, int] = {}
        blocks: list[Block] = []
        while True:
            self.skip(newlines=True)
            if self.i >= len(self.s):
                if closing:
                    raise self.error("missing }")
                return attrs, lines, blocks
            if self.s[self.i] == "}":
                if not closing:
                    raise self.error("unexpected }")
                self.i += 1
                return attrs, lines, blocks
            line = self.line()
            m = IDENT.match(self.s, self.i)
            if not m:
                raise self.error(f"expected a name, found {self.s[self.i : self.i + 20]!r}")
            name = m.group(0)
            self.i = m.end()
            self.skip(newlines=False)
            if self.s.startswith("=", self.i) and not self.s.startswith("==", self.i):
                self.i += 1
                if name in attrs:
                    raise self.error(f"duplicate attribute {name!r}")
                attrs[name] = self.expression()
                lines[name] = line
                continue
            labels: list[str] = []
            while self.i < len(self.s) and self.s[self.i] != "{":
                if self.s[self.i] == '"':
                    labels.append(self.label())
                else:
                    m = IDENT.match(self.s, self.i)
                    if not m:
                        raise self.error(f"bad block header for {name!r}")
                    labels.append(m.group(0))
                    self.i = m.end()
                self.skip(newlines=False)
            if self.i >= len(self.s):
                raise self.error(f"block {name!r} has no body")
            self.i += 1
            a, ln, b = self.body(closing=True)
            blocks.append(Block(name, tuple(labels), a, b, self.file, line, ln))

    def label(self) -> str:
        j = self.i + 1
        out: list[str] = []
        while j < len(self.s) and self.s[j] != '"':
            if self.s[j] == "\n":
                raise self.error("newline in a block label")
            if self.s[j] == "\\":
                j += 1
            out.append(self.s[j])
            j += 1
        self.i = j + 1
        return "".join(out)

    def expression(self) -> str:
        """Raw text to the end of the attribute: a newline (or a one-line block's `}`) outside
        brackets, strings and heredocs. Comments are dropped."""
        s = self.s
        depth = 0
        out: list[str] = []
        self.skip(newlines=False)
        while self.i < len(s):
            c = s[self.i]
            if c == '"':
                start = self.i
                self.quoted()
                out.append(s[start : self.i])
                continue
            if c == "<" and HEREDOC.match(s, self.i):
                out.append(self.heredoc())
                continue
            if c == "#" or s.startswith("//", self.i) or s.startswith("/*", self.i):
                self.skip(newlines=False)
                continue
            if c in "([{":
                depth += 1
            elif c in ")]}":
                if depth == 0:
                    if c == "}":
                        break
                    raise self.error(f"unbalanced {c!r}")
                depth -= 1
            elif c == "\n" and depth == 0:
                break
            out.append(c)
            self.i += 1
        text = "".join(out).strip()
        if not text:
            raise self.error("empty expression")
        if depth:
            raise self.error("unclosed bracket")
        return text

    def quoted(self) -> None:
        s = self.s
        self.i += 1
        while self.i < len(s):
            c = s[self.i]
            if c == "\\":
                self.i += 2
            elif c == '"':
                self.i += 1
                return
            elif c == "\n":
                raise self.error("newline in a string")
            elif s.startswith("$${", self.i) or s.startswith("%%{", self.i):
                self.i += 3
            elif c in "$%" and s.startswith("{", self.i + 1):
                self.i += 2
                self.template()
            else:
                self.i += 1
        raise self.error("unterminated string")

    def template(self) -> None:
        depth = 0
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == '"':
                self.quoted()
                continue
            if c in "([{":
                depth += 1
            elif c in ")]}":
                if depth == 0:
                    if c != "}":
                        raise self.error(f"unbalanced {c!r} in an interpolation")
                    self.i += 1
                    return
                depth -= 1
            self.i += 1
        raise self.error("unterminated interpolation")

    def heredoc(self) -> str:
        m = HEREDOC.match(self.s, self.i)
        assert m is not None
        marker, j = m.group(2), m.end()
        while True:
            k = self.s.find("\n", j)
            end = len(self.s) if k < 0 else k
            if self.s[j:end].strip() == marker:
                self.i = end
                return self.s[m.start() : end]
            if k < 0:
                raise self.error(f"unterminated heredoc {marker}")
            j = k + 1


def parse(text: str, file: str = "<string>") -> Block:
    """Parse a whole file; the result is a root block with type "" (attributes for .tfvars)."""
    reader = _Reader(text, file)
    attrs, lines, blocks = reader.body(closing=False)
    return Block("", (), attrs, blocks, file, 1, lines)


def split_top(text: str, sep: str = ",") -> list[str]:
    """Split at separators outside brackets and strings."""
    parts: list[str] = []
    depth, start, i, in_str = 0, 0, 0, False
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def literal(expr: str) -> object:
    e = expr.strip()
    if e in ("true", "false"):
        return e == "true"
    if e == "null":
        return None
    if re.fullmatch(r"-?\d+", e):
        return int(e)
    if re.fullmatch(r"-?\d+\.\d+", e):
        return float(e)
    if len(e) >= 2 and e[0] == '"' and e[-1] == '"':
        inner = e[1:-1]
        bare = inner.replace("\\\\", "").replace('\\"', "")
        if '"' in bare:
            return UNKNOWN  # e.g. "a" == "b"
        plain = bare.replace("$${", "").replace("%%{", "")
        if "${" in plain or "%{" in plain:
            return UNKNOWN
        return inner.replace('\\"', '"').replace("\\\\", "\\").replace("$${", "${")
    if e.startswith("[") and e.endswith("]"):
        values = [literal(x) for x in split_top(e[1:-1])]
        return UNKNOWN if any(v is UNKNOWN for v in values) else values
    return UNKNOWN


def code_text(expr: str) -> str:
    """The expression with the text of string literals blanked; interpolations are kept."""
    out: list[str] = []
    n = len(expr)

    def code(i: int, in_template: bool) -> int:
        depth = 0
        while i < n:
            c = expr[i]
            if c == '"':
                out.append('"')
                i = string(i + 1)
                out.append('"')
                continue
            if in_template:
                if c in "([{":
                    depth += 1
                elif c in ")]}":
                    if depth == 0 and c == "}":
                        return i + 1
                    depth -= 1
            out.append(c)
            i += 1
        return i

    def string(i: int) -> int:
        while i < n:
            c = expr[i]
            if c == "\\":
                out.append("  ")
                i += 2
            elif c == '"':
                return i + 1
            elif expr.startswith("$${", i) or expr.startswith("%%{", i):
                out.append("   ")
                i += 3
            elif c in "$%" and expr.startswith("{", i + 1):
                out.append(" (")
                i = code(i + 2, in_template=True)
                out.append(") ")
            else:
                out.append(" ")
                i += 1
        return i

    code(0, in_template=False)
    return "".join(out)


@dataclass(frozen=True)
class Ref:
    kind: str  # var | local | module | data | resource
    name: str  # variable/local/module name, or "type.name" for data and resources
    attr: str | None = None


def references(expr: str) -> list[Ref]:
    text = code_text(expr)
    refs: list[Ref] = []
    for m in NAMED_REF.finditer(text):
        kind, first, second = m.group(1), m.group(2), m.group(3)
        if kind == "data":
            if second:
                refs.append(Ref("data", f"{first}.{second}"))
        elif kind == "module":
            refs.append(Ref("module", first, second))
        else:
            refs.append(Ref(kind, first))
    refs.extend(Ref("resource", f"{m.group(1)}.{m.group(2)}") for m in RESOURCE_REF.finditer(text))
    return refs


def meta_references(expr: str) -> set[str]:
    return {m.group(1).split(".")[0] for m in META_REF.finditer(code_text(expr))}
