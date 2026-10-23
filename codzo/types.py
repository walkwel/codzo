"""Language-neutral type system used in problem signatures.

Grammar (whitespace-insensitive)::

    type    := base ("[]")*
    base    := "int" | "long" | "double" | "bool" | "char" | "string"
             | "ListNode" | "TreeNode"
             | "list" "<" type ">"
             | "map" "<" keytype "," type ">"
             | StructName                      # declared in the problem's `structs:`
    keytype := "int" | "long" | "string" | "char"

``T[]`` is a fixed-size array (Java ``int[]``) and ``list<T>`` a growable list
(Java ``List<Integer>``). Both are ``vector<T>`` in C++, ``List[T]`` in Python and
pointer + size in C. Values travel between the judge and the drivers as JSON:

* ``int``/``long``/``double`` -> number, ``bool`` -> true/false, ``char``/``string`` -> string
* arrays/lists -> JSON arrays, ``map`` -> JSON object (non-string keys are stringified)
* ``ListNode`` -> ``[1,2,3]``, ``TreeNode`` -> LeetCode level order ``[1,null,2]``
* structs -> JSON objects keyed by field name
"""

from __future__ import annotations

import keyword
import re
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping

SCALARS = ("int", "long", "double", "bool", "char", "string")
NODES = ("ListNode", "TreeNode")
MAP_KEYS = ("int", "long", "string", "char")
BUILTIN_NAMES = frozenset(SCALARS + NODES + ("list", "map", "void"))

INT32 = (-(2**31), 2**31 - 1)
INT64 = (-(2**63), 2**63 - 1)


class TypeErrorInSpec(ValueError):
    """A problem definition uses an invalid type or identifier."""


@dataclass(frozen=True)
class Type:
    kind: str  # scalar name | "array" | "list" | "map" | "ListNode" | "TreeNode" | "struct" | "void"
    elem: Type | None = None  # array/list element, map value
    key: Type | None = None  # map key
    name: str | None = None  # struct name

    # ---- classification -------------------------------------------------------------
    @property
    def is_scalar(self) -> bool:
        return self.kind in SCALARS

    @property
    def is_sequence(self) -> bool:
        return self.kind in ("array", "list")

    @property
    def is_node(self) -> bool:
        return self.kind in NODES

    @property
    def is_void(self) -> bool:
        return self.kind == "void"

    # ---- rendering ------------------------------------------------------------------
    def __str__(self) -> str:
        if self.kind == "array":
            return f"{self.elem}[]"
        if self.kind == "list":
            return f"list<{self.elem}>"
        if self.kind == "map":
            return f"map<{self.key},{self.elem}>"
        if self.kind == "struct":
            return str(self.name)
        return self.kind

    def mangle(self) -> str:
        """Identifier-safe unique name, used to name generated helper functions."""
        if self.kind == "array":
            return f"A_{self.elem.mangle()}"
        if self.kind == "list":
            return f"L_{self.elem.mangle()}"
        if self.kind == "map":
            return f"M_{self.key.mangle()}_{self.elem.mangle()}"
        if self.kind == "struct":
            return f"S_{self.name}"
        return self.kind

    def descriptor(self) -> tuple:
        """Plain-tuple form consumed by the Python runtime (`cz_runtime`)."""
        if self.kind in ("array", "list"):
            return (self.kind, self.elem.descriptor())
        if self.kind == "map":
            return ("map", self.key.descriptor(), self.elem.descriptor())
        if self.kind == "struct":
            return ("struct", self.name)
        return (self.kind,)

    def walk(self) -> Iterator[Type]:
        yield self
        if self.key is not None:
            yield from self.key.walk()
        if self.elem is not None:
            yield from self.elem.walk()


VOID = Type("void")


@dataclass(frozen=True)
class Field:
    name: str
    type: Type


@dataclass(frozen=True)
class StructDef:
    name: str
    fields: tuple[Field, ...]


# ------------------------------------------------------------------------------------------
# parsing
# ------------------------------------------------------------------------------------------
_TOKEN = re.compile(r"\s*(?:(\[\])|([A-Za-z_][A-Za-z0-9_]*)|([<>,]))")


def _tokenize(text: str) -> list[str]:
    tokens, pos = [], 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise TypeErrorInSpec(f"invalid type {text!r} near {text[pos:]!r}")
        tokens.append(m.group(1) or m.group(2) or m.group(3))
        pos = m.end()
    return tokens


def parse_type(text: str, struct_names: frozenset[str] | set[str] = frozenset(), *, allow_void: bool = False) -> Type:
    text = str(text)
    tokens = _tokenize(text)
    if allow_void and tokens == ["void"]:
        return VOID
    pos = 0

    def peek() -> str | None:
        return tokens[pos] if pos < len(tokens) else None

    def take(expected: str | None = None) -> str:
        nonlocal pos
        tok = peek()
        if tok is None or (expected is not None and tok != expected):
            raise TypeErrorInSpec(f"invalid type {text!r}: expected {expected or 'a type'}")
        pos += 1
        return tok

    def parse() -> Type:
        word = take()
        if word in SCALARS or word in NODES:
            t = Type(word)
        elif word == "list":
            take("<")
            t = Type("list", elem=parse())
            take(">")
        elif word == "map":
            take("<")
            key = parse()
            if key.kind not in MAP_KEYS:
                raise TypeErrorInSpec(f"invalid type {text!r}: map keys must be one of {MAP_KEYS}")
            take(",")
            t = Type("map", key=key, elem=parse())
            take(">")
        elif word in struct_names:
            t = Type("struct", name=word)
        else:
            raise TypeErrorInSpec(f"invalid type {text!r}: unknown type {word!r}")
        while peek() == "[]":
            take()
            if t.kind in ("list", "map"):
                # Java cannot create arrays of generic types; use list<list<T>> instead.
                raise TypeErrorInSpec(f"invalid type {text!r}: arrays of list<>/map<> are not supported, use list<...>")
            t = Type("array", elem=t)
        return t

    result = parse()
    if pos != len(tokens):
        raise TypeErrorInSpec(f"invalid type {text!r}: unexpected {tokens[pos]!r}")
    return result


# ------------------------------------------------------------------------------------------
# identifiers
# ------------------------------------------------------------------------------------------
_JAVA_KEYWORDS = """abstract assert boolean break byte case catch char class const continue default do
double else enum extends final finally float for goto if implements import instanceof int interface
long native new package private protected public return short static strictfp super switch
synchronized this throw throws transient try void volatile while true false null var record yield""".split()
_CPP_KEYWORDS = """alignas alignof and and_eq asm auto bitand bitor bool break case catch char char8_t
char16_t char32_t class compl concept const consteval constexpr constinit const_cast continue co_await
co_return co_yield decltype default delete do double dynamic_cast else enum explicit export extern false
float for friend goto if inline int long mutable namespace new noexcept not not_eq nullptr operator or
or_eq private protected public register reinterpret_cast requires return short signed sizeof static
static_assert static_cast struct switch template this thread_local throw true try typedef typeid typename
union unsigned using virtual void volatile wchar_t while xor xor_eq main std string vector map""".split()
_C_KEYWORDS = """auto break case char const continue default do double else enum extern float for goto if
inline int long register restrict return short signed sizeof static struct switch typedef union unsigned
void volatile while _Bool _Complex _Imaginary bool true false NULL""".split()

RESERVED = frozenset(keyword.kwlist) | frozenset(_JAVA_KEYWORDS) | frozenset(_CPP_KEYWORDS) | frozenset(_C_KEYWORDS) | {
    "self",
    "Solution",
    "Main",
    "Cz",
}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def validate_identifier(name: str, what: str) -> str:
    if not isinstance(name, str) or not _IDENT.match(name):
        raise TypeErrorInSpec(f"{what} {name!r} is not a valid identifier")
    if name in RESERVED or name.lower().startswith(("cz_", "_cz")):
        raise TypeErrorInSpec(f"{what} {name!r} is reserved in one of the supported languages")
    return name


def parse_structs(raw: Mapping[str, Any] | None) -> dict[str, StructDef]:
    """Parse ``structs: {Name: [{name: f, type: t}, ...]}`` and check for recursion."""
    raw = raw or {}
    names = set(raw)
    for n in names:
        validate_identifier(n, "struct name")
        if n in BUILTIN_NAMES:
            raise TypeErrorInSpec(f"struct name {n!r} clashes with a built-in type")
    structs: dict[str, StructDef] = {}
    for n, fields in raw.items():
        if not isinstance(fields, list) or not fields:
            raise TypeErrorInSpec(f"struct {n!r} needs a non-empty list of fields")
        seen, parsed = set(), []
        for f in fields:
            fname = validate_identifier(f.get("name"), f"field of {n}")
            if fname in seen:
                raise TypeErrorInSpec(f"struct {n!r} has duplicate field {fname!r}")
            seen.add(fname)
            parsed.append(Field(fname, parse_type(f.get("type"), names)))
        structs[n] = StructDef(n, tuple(parsed))

    # structs may not contain themselves (directly or indirectly)
    def visit(n: str, stack: tuple[str, ...]) -> None:
        if n in stack:
            raise TypeErrorInSpec(f"recursive struct definition: {' -> '.join(stack + (n,))}")
        for f in structs[n].fields:
            for t in f.type.walk():
                if t.kind == "struct":
                    visit(t.name, stack + (n,))

    for n in structs:
        visit(n, ())
    return structs


def struct_order(structs: Mapping[str, StructDef]) -> list[StructDef]:
    """Structs sorted so every struct comes after the structs it embeds (for C/C++)."""
    done: dict[str, StructDef] = {}

    def visit(n: str) -> None:
        if n in done:
            return
        for f in structs[n].fields:
            for t in f.type.walk():
                if t.kind == "struct":
                    visit(t.name)
        done[n] = structs[n]

    for n in structs:
        visit(n)
    return list(done.values())


# ------------------------------------------------------------------------------------------
# JSON-level validation (custom inputs, generated tests)
# ------------------------------------------------------------------------------------------
def validate_value(value: Any, t: Type, structs: Mapping[str, StructDef], path: str = "value") -> None:
    """Raise ValueError if ``value`` (already JSON-decoded) does not fit type ``t``."""

    def fail(msg: str) -> None:
        raise ValueError(f"{path}: {msg}")

    k = t.kind
    if k in ("int", "long"):
        if isinstance(value, bool) or not isinstance(value, int):
            fail(f"expected an integer, got {type(value).__name__}")
        lo, hi = INT32 if k == "int" else INT64
        if not lo <= value <= hi:
            fail(f"{value} is out of range for {k}")
    elif k == "double":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            fail(f"expected a number, got {type(value).__name__}")
    elif k == "bool":
        if not isinstance(value, bool):
            fail(f"expected true/false, got {type(value).__name__}")
    elif k == "char":
        if not isinstance(value, str) or len(value) != 1 or ord(value) > 127:
            fail("expected a single ASCII character string")
    elif k == "string":
        if not isinstance(value, str):
            fail(f"expected a string, got {type(value).__name__}")
    elif k in ("array", "list"):
        if not isinstance(value, list):
            fail(f"expected a list, got {type(value).__name__}")
        for i, item in enumerate(value):
            validate_value(item, t.elem, structs, f"{path}[{i}]")
    elif k == "map":
        if not isinstance(value, dict):
            fail(f"expected an object, got {type(value).__name__}")
        for key, item in value.items():
            if t.key.kind in ("int", "long"):
                try:
                    validate_value(int(key), t.key, structs, f"{path} key")
                except (TypeError, ValueError) as e:
                    fail(f"invalid key {key!r}: {e}")
            elif t.key.kind == "char" and len(key) != 1:
                fail(f"invalid key {key!r}: expected a single character")
            validate_value(item, t.elem, structs, f"{path}[{key!r}]")
    elif k == "ListNode":
        if not isinstance(value, list):
            fail("expected a list of integers")
        for i, item in enumerate(value):
            validate_value(item, Type("int"), structs, f"{path}[{i}]")
    elif k == "TreeNode":
        if not isinstance(value, list):
            fail("expected a level-order list of integers/null")
        if value and value[0] is None:
            fail("level-order list must not start with null (use [] for an empty tree)")
        for i, item in enumerate(value):
            if item is not None:
                validate_value(item, Type("int"), structs, f"{path}[{i}]")
    elif k == "struct":
        sd = structs[t.name]
        if not isinstance(value, dict):
            fail(f"expected an object for {t.name}")
        names = {f.name for f in sd.fields}
        extra = set(value) - names
        if extra:
            fail(f"unknown field(s) for {t.name}: {sorted(extra)}")
        for f in sd.fields:
            if f.name not in value:
                fail(f"missing field {f.name!r} for {t.name}")
            validate_value(value[f.name], f.type, structs, f"{path}.{f.name}")
    else:  # pragma: no cover - parse_type never produces other kinds
        fail(f"unsupported type {t}")


@dataclass(frozen=True)
class Param:
    name: str
    type: Type


@dataclass(frozen=True)
class Signature:
    function: str
    params: tuple[Param, ...]
    returns: Type
    output_param: str | None = None  # for `returns: void` problems that mutate an argument
    structs: Mapping[str, StructDef] = field(default_factory=dict)

    @property
    def result_type(self) -> Type:
        """Type of the value the judge receives (the mutated argument for void problems)."""
        if self.returns.is_void:
            return self.param(self.output_param).type
        return self.returns

    def param(self, name: str | None) -> Param:
        for p in self.params:
            if p.name == name:
                return p
        raise KeyError(name)

    def all_types(self) -> Iterator[Type]:
        for p in self.params:
            yield from p.type.walk()
        if not self.returns.is_void:
            yield from self.returns.walk()
        for sd in self.structs.values():
            for f in sd.fields:
                yield from f.type.walk()

    def uses(self, kind: str) -> bool:
        return any(t.kind == kind for t in self.all_types())

    @property
    def nodes(self) -> tuple[str, ...]:
        return tuple(n for n in NODES if self.uses(n))
