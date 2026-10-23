"""C driver generator (GCC 14, -std=gnu17), following LeetCode's C conventions.

Value shapes in C:

* single value  - int, long long, double, bool, char, char* (string), struct ListNode*,
  struct TreeNode*, struct <Name> (by value)
* 1-D sequence  - ``T* name, int nameSize`` (returns use ``int* returnSize``)
* 2-D sequence  - ``T** name, int nameSize, int* nameColSize`` (returns use
  ``int* returnSize, int** returnColumnSizes``)
* map<K,V>      - an array of ``struct <K><V>Entry { key; value; }`` plus a size

Deeper nesting (3-D arrays, maps of arrays, arrays of maps) has no idiomatic C form; such
problems are simply not offered in C. The driver's ``main`` is placed *before* the
candidate's code (with a prototype), so macros in the submission cannot break it.
"""

from __future__ import annotations

from ..types import Signature, StructDef, Type, struct_order
from .base import Generator, block_comment, indent, runtime_source

_HEADERS = """\
#include <assert.h>
#include <ctype.h>
#include <limits.h>
#include <math.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
"""

_LIST_NODE = "struct ListNode {\n    int val;\n    struct ListNode *next;\n};\n"
_TREE_NODE = "struct TreeNode {\n    int val;\n    struct TreeNode *left;\n    struct TreeNode *right;\n};\n"

_NODE_CODEC = {
    "ListNode": """\
static struct ListNode* cz_r_ListNode(void) {
    int n = 0;
    int* v = cz_r_A_int(&n);
    struct ListNode* head = NULL;
    struct ListNode** tail = &head;
    for (int i = 0; i < n; i++) {
        struct ListNode* node = (struct ListNode*)cz_alloc(sizeof *node);
        node->val = v[i];
        node->next = NULL;
        *tail = node;
        tail = &node->next;
    }
    free(v);
    return head;
}
static void cz_w_ListNode(struct ListNode* head) {
    struct ListNode *slow = head, *fast = head;
    while (fast && fast->next) {
        slow = slow->next;
        fast = fast->next->next;
        if (slow == fast) cz_output_error("the returned linked list contains a cycle");
    }
    cz_putc('[');
    for (struct ListNode* c = head; c; c = c->next) {
        if (c != head) cz_putc(',');
        cz_w_int(c->val);
    }
    cz_putc(']');
}
""",
    "TreeNode": """\
static struct TreeNode* cz_new_tree(int v) {
    struct TreeNode* t = (struct TreeNode*)cz_alloc(sizeof *t);
    t->val = v;
    t->left = t->right = NULL;
    return t;
}
static struct TreeNode* cz_r_TreeNode(void) {
    int cap = 16, n = 0;
    int* vals = (int*)cz_alloc(sizeof(int) * cap);
    bool* has = (bool*)cz_alloc(sizeof(bool) * cap);
    cz_expect('[');
    if (!cz_accept(']')) {
        do {
            if (n == cap) {
                cap *= 2;
                vals = (int*)cz_grow(vals, sizeof(int) * cap);
                has = (bool*)cz_grow(has, sizeof(bool) * cap);
            }
            if (cz_accept_null()) { has[n] = false; vals[n] = 0; }
            else { has[n] = true; vals[n] = cz_read_int(); }
            n++;
        } while (cz_accept(','));
        cz_expect(']');
    }
    struct TreeNode* root = NULL;
    if (n > 0 && has[0]) {
        struct TreeNode** q = (struct TreeNode**)cz_alloc(sizeof(*q) * n);
        int qh = 0, qt = 0, i = 1;
        root = cz_new_tree(vals[0]);
        q[qt++] = root;
        while (qh < qt && i < n) {
            struct TreeNode* node = q[qh++];
            if (has[i]) { node->left = cz_new_tree(vals[i]); q[qt++] = node->left; }
            i++;
            if (i < n && has[i]) { node->right = cz_new_tree(vals[i]); q[qt++] = node->right; }
            i++;
        }
        free(q);
    }
    free(vals);
    free(has);
    return root;
}
static void cz_w_TreeNode(struct TreeNode* root) {
    size_t cap = 64, n = 0, nodes = 0;
    struct TreeNode** order = (struct TreeNode**)cz_alloc(sizeof(*order) * cap);
    if (root) { order[n++] = root; nodes = 1; }
    for (size_t i = 0; i < n; i++) {
        struct TreeNode* t = order[i];
        if (!t) continue;
        if (n + 2 > cap) { cap *= 2; order = (struct TreeNode**)cz_grow(order, sizeof(*order) * cap); }
        order[n++] = t->left;
        order[n++] = t->right;
        nodes += (t->left != NULL) + (t->right != NULL);
        if (nodes > 8000000) cz_output_error("the returned tree is too large or contains a cycle");
    }
    while (n > 0 && !order[n - 1]) n--;
    cz_putc('[');
    for (size_t i = 0; i < n; i++) {
        if (i) cz_putc(',');
        if (order[i]) cz_w_int(order[i]->val);
        else cz_null();
    }
    cz_putc(']');
    free(order);
}
""",
}

_PASCAL = {"int": "Int", "long": "Long", "double": "Double", "bool": "Bool", "char": "Char", "string": "String"}


def is_single(t: Type) -> bool:
    return t.is_scalar or t.is_node or t.kind == "struct"


def shape(t: Type) -> str | None:
    if is_single(t):
        return "single"
    if t.is_sequence:
        if is_single(t.elem):
            return "array1"
        if t.elem.is_sequence and is_single(t.elem.elem):
            return "array2"
        return None
    if t.kind == "map" and is_single(t.elem):
        return "map"
    return None


def ctype(t: Type) -> str:
    """C type of a *single* value."""
    simple = {"int": "int", "long": "long long", "double": "double", "bool": "bool", "char": "char", "string": "char*"}
    if t.kind in simple:
        return simple[t.kind]
    if t.is_node:
        return f"struct {t.kind}*"
    if t.kind == "struct":
        return f"struct {t.name}"
    raise AssertionError(t)


def entry_name(t: Type) -> str:
    def part(x: Type) -> str:
        return _PASCAL.get(x.kind) or (x.name if x.kind == "struct" else x.kind)

    return f"{part(t.key)}{part(t.elem)}Entry"


def decl_parts(t: Type, name: str) -> list[tuple[str, str]]:
    """(C type, variable name) pairs representing a value (parameter or struct field)."""
    s = shape(t)
    if s == "single":
        return [(ctype(t), name)]
    if s == "array1":
        return [(ctype(t.elem) + "*", name), ("int", name + "Size")]
    if s == "array2":
        return [(ctype(t.elem.elem) + "**", name), ("int", name + "Size"), ("int*", name + "ColSize")]
    if s == "map":
        return [(f"struct {entry_name(t)}*", name), ("int", name + "Size")]
    raise AssertionError(t)


class _Codec:
    """Collects reader/writer functions (C has no generics, so one per shape/type)."""

    def __init__(self) -> None:
        self.functions: dict[str, str] = {}
        self.entries: dict[str, Type] = {}

    def _define(self, name: str, build) -> str:
        if name not in self.functions:
            self.functions[name] = ""
            self.functions[name] = build()
        return name

    # ---- single values ---------------------------------------------------------------
    def read_single(self, t: Type) -> str:
        k = t.kind
        simple = {"int": "cz_read_int()", "long": "cz_read_ll()", "double": "cz_read_double()", "bool": "cz_read_bool()", "char": "cz_read_char()", "string": "cz_read_str()"}
        if k in simple:
            return simple[k]
        if k == "ListNode":
            self.read_into(Type("array", elem=Type("int")), "cz_unused")  # cz_r_ListNode uses cz_r_A_int
            self.functions.setdefault("cz_ListNode", _NODE_CODEC["ListNode"])
            return "cz_r_ListNode()"
        if k == "TreeNode":
            self.functions.setdefault("cz_TreeNode", _NODE_CODEC["TreeNode"])
            return "cz_r_TreeNode()"
        return f"cz_r_S_{t.name}()"

    def write_single(self, t: Type, expr: str) -> str:
        k = t.kind
        simple = {"int": "cz_w_int", "long": "cz_w_ll", "double": "cz_w_double", "bool": "cz_w_bool", "char": "cz_w_char", "string": "cz_w_str"}
        if k in simple:
            return f"{simple[k]}({expr});"
        if t.is_node:
            self.read_single(t)  # node codec lives in one block
            return f"cz_w_{k}({expr});"
        return f"cz_w_S_{t.name}({expr});"

    # ---- any supported shape -----------------------------------------------------------
    def read_into(self, t: Type, name: str) -> list[str]:
        """Statements that read a value into ``name`` (+ companion size variables)."""
        s = shape(t)
        if s == "single":
            return [f"{name} = {self.read_single(t)};"]
        if s == "array1":
            fn = self._define(f"cz_r_A_{t.elem.mangle()}", lambda: self._array1_reader(t.elem))
            return [f"{name} = {fn}(&{name}Size);"]
        if s == "array2":
            inner = Type("array", elem=t.elem.elem)
            self.read_into(inner, "cz_unused")
            fn = self._define(f"cz_r_AA_{t.elem.elem.mangle()}", lambda: self._array2_reader(t.elem.elem))
            return [f"{name} = {fn}(&{name}Size, &{name}ColSize);"]
        if s == "map":
            self.entries[entry_name(t)] = t
            fn = self._define(f"cz_r_{t.mangle()}", lambda: self._map_reader(t))
            return [f"{name} = {fn}(&{name}Size);"]
        raise AssertionError(t)

    def write_from(self, t: Type, name: str) -> str:
        s = shape(t)
        if s == "single":
            return self.write_single(t, name)
        if s == "array1":
            fn = self._define(f"cz_w_A_{t.elem.mangle()}", lambda: self._array1_writer(t.elem))
            return f"{fn}({name}, {name}Size);"
        if s == "array2":
            self.write_from(Type("array", elem=t.elem.elem), "cz_unused")
            fn = self._define(f"cz_w_AA_{t.elem.elem.mangle()}", lambda: self._array2_writer(t.elem.elem))
            return f"{fn}({name}, {name}Size, {name}ColSize);"
        if s == "map":
            self.entries[entry_name(t)] = t
            fn = self._define(f"cz_w_{t.mangle()}", lambda: self._map_writer(t))
            return f"{fn}({name}, {name}Size);"
        raise AssertionError(t)

    # ---- generated bodies --------------------------------------------------------------
    def _array1_reader(self, e: Type) -> str:
        ct = ctype(e)
        return (
            f"static {ct}* cz_r_A_{e.mangle()}(int* size) {{\n"
            f"    int cap = 16, n = 0;\n    {ct}* a = ({ct}*)cz_alloc(sizeof({ct}) * cap);\n"
            "    cz_expect('[');\n    if (!cz_accept(']')) {\n        do {\n"
            f"            if (n == cap) {{ cap *= 2; a = ({ct}*)cz_grow(a, sizeof({ct}) * cap); }}\n"
            f"            a[n++] = {self.read_single(e)};\n"
            "        } while (cz_accept(','));\n        cz_expect(']');\n    }\n    *size = n;\n    return a;\n}\n"
        )

    def _array2_reader(self, e: Type) -> str:
        ct, m = ctype(e), e.mangle()
        return (
            f"static {ct}** cz_r_AA_{m}(int* size, int** cols) {{\n"
            f"    int cap = 16, n = 0;\n    {ct}** a = ({ct}**)cz_alloc(sizeof({ct}*) * cap);\n"
            "    int* c = (int*)cz_alloc(sizeof(int) * cap);\n"
            "    cz_expect('[');\n    if (!cz_accept(']')) {\n        do {\n"
            "            if (n == cap) {\n                cap *= 2;\n"
            f"                a = ({ct}**)cz_grow(a, sizeof({ct}*) * cap);\n"
            "                c = (int*)cz_grow(c, sizeof(int) * cap);\n            }\n"
            f"            a[n] = cz_r_A_{m}(&c[n]);\n            n++;\n"
            "        } while (cz_accept(','));\n        cz_expect(']');\n    }\n    *size = n;\n    *cols = c;\n    return a;\n}\n"
        )

    def _map_reader(self, t: Type) -> str:
        en = entry_name(t)
        key = {
            "string": "a[n].key = k;",
            "int": "a[n].key = (int)strtoll(k, NULL, 10);\n            free(k);",
            "long": "a[n].key = strtoll(k, NULL, 10);\n            free(k);",
            "char": "a[n].key = k[0];\n            free(k);",
        }[t.key.kind]
        return (
            f"static struct {en}* cz_r_{t.mangle()}(int* size) {{\n"
            f"    int cap = 16, n = 0;\n    struct {en}* a = (struct {en}*)cz_alloc(sizeof(*a) * cap);\n"
            "    cz_expect('{');\n    if (!cz_accept('}')) {\n        do {\n"
            f"            if (n == cap) {{ cap *= 2; a = (struct {en}*)cz_grow(a, sizeof(*a) * cap); }}\n"
            f"            char* k = cz_read_key();\n            {key}\n"
            f"            a[n].value = {self.read_single(t.elem)};\n            n++;\n"
            "        } while (cz_accept(','));\n        cz_expect('}');\n    }\n    *size = n;\n    return a;\n}\n"
        )

    def _array1_writer(self, e: Type) -> str:
        ct = ctype(e)
        return (
            f"static void cz_w_A_{e.mangle()}({ct}* a, int n) {{\n    cz_check_array(a, n);\n    cz_putc('[');\n"
            f"    for (int i = 0; i < n; i++) {{\n        if (i) cz_putc(',');\n        {self.write_single(e, 'a[i]')}\n    }}\n"
            "    cz_putc(']');\n}\n"
        )

    def _array2_writer(self, e: Type) -> str:
        ct, m = ctype(e), e.mangle()
        return (
            f"static void cz_w_AA_{m}({ct}** a, int n, int* cols) {{\n    cz_check_array(a, n);\n"
            '    if (n > 0 && cols == NULL) cz_output_error("*returnColumnSizes was not set");\n    cz_putc(\'[\');\n'
            f"    for (int i = 0; i < n; i++) {{\n        if (i) cz_putc(',');\n        cz_w_A_{m}(a[i], cols[i]);\n    }}\n"
            "    cz_putc(']');\n}\n"
        )

    def _map_writer(self, t: Type) -> str:
        en = entry_name(t)
        key = {
            "string": "cz_w_str(a[i].key);",
            "char": "cz_w_char(a[i].key);",
            "int": '{ char b[32]; snprintf(b, sizeof b, "%lld", (long long)a[i].key); cz_w_str(b); }',
            "long": '{ char b[32]; snprintf(b, sizeof b, "%lld", (long long)a[i].key); cz_w_str(b); }',
        }[t.key.kind]
        return (
            f"static void cz_w_{t.mangle()}(struct {en}* a, int n) {{\n    cz_check_array(a, n);\n    cz_putc('{{');\n"
            f"    for (int i = 0; i < n; i++) {{\n        if (i) cz_putc(',');\n        {key}\n        cz_putc(':');\n"
            f"        {self.write_single(t.elem, 'a[i].value')}\n    }}\n    cz_putc('}}');\n}}\n"
        )

    def struct_codec(self, sd: StructDef) -> None:
        def reader() -> str:
            branches = []
            for f in sd.fields:
                stmts = " ".join(self.read_into(f.type, f"v.{f.name}"))
                branches.append(f'if (strcmp(k, "{f.name}") == 0) {{ {stmts} }}')
            chain = "\n            else ".join(branches)
            return (
                f"static struct {sd.name} cz_r_S_{sd.name}(void) {{\n"
                f"    struct {sd.name} v;\n    memset(&v, 0, sizeof v);\n"
                "    cz_expect('{');\n    if (!cz_accept('}')) {\n        do {\n            char* k = cz_read_key();\n"
                f"            {chain}\n"
                '            else cz_internal("malformed input: unknown struct field");\n            free(k);\n'
                "        } while (cz_accept(','));\n        cz_expect('}');\n    }\n    return v;\n}\n"
            )

        def writer() -> str:
            parts = []
            for i, f in enumerate(sd.fields):
                sep = "    cz_putc(',');\n" if i else ""
                parts.append(f'{sep}    cz_w_str("{f.name}");\n    cz_putc(\':\');\n    {self.write_from(f.type, "v." + f.name)}\n')
            return f"static void cz_w_S_{sd.name}(struct {sd.name} v) {{\n    cz_putc('{{');\n" + "".join(parts) + "    cz_putc('}');\n}\n"

        self._define(f"cz_r_S_{sd.name}", reader)
        self._define(f"cz_w_S_{sd.name}", writer)


class CGenerator(Generator):
    language = "c"

    def unsupported_reason(self, sig: Signature) -> str | None:
        types = [(p.name, p.type) for p in sig.params]
        if not sig.returns.is_void:
            types.append(("return value", sig.returns))
        for sd in sig.structs.values():
            types += [(f"{sd.name}.{f.name}", f.type) for f in sd.fields]
        for where, t in types:
            if shape(t) is None:
                return f"C has no idiomatic representation for {where} of type {t}"
        return None

    # ---- declarations ------------------------------------------------------------------
    def _collect_entries(self, sig: Signature) -> list[Type]:
        found: dict[str, Type] = {}
        for t in sig.all_types():
            if t.kind == "map" and shape(t) == "map":
                found.setdefault(entry_name(t), t)
        return list(found.values())

    def struct_source(self, sd: StructDef) -> str:
        fields = "".join(f"    {ct} {n};\n" for f in sd.fields for ct, n in decl_parts(f.type, f.name))
        return f"typedef struct {sd.name} {{\n{fields}}} {sd.name};\n"

    def entry_source(self, t: Type) -> str:
        en = entry_name(t)
        return f"typedef struct {en} {{\n    {ctype(t.key)} key;\n    {ctype(t.elem)} value;\n}} {en};\n"

    def definitions_source(self, sig: Signature) -> str:
        parts = []
        if "ListNode" in sig.nodes:
            parts.append(_LIST_NODE)
        if "TreeNode" in sig.nodes:
            parts.append(_TREE_NODE)
        ordered = struct_order(sig.structs)
        # map entries may hold structs (by value) and structs may hold entry arrays (by pointer)
        for sd in ordered:
            parts.append(f"struct {sd.name};")
        for t in self._collect_entries(sig):
            if t.elem.kind != "struct":
                parts.append(self.entry_source(t))
        parts += [self.struct_source(sd) for sd in ordered]
        for t in self._collect_entries(sig):
            if t.elem.kind == "struct":
                parts.append(self.entry_source(t))
        return "\n".join(parts)

    def prototype(self, sig: Signature) -> str:
        params = [f"{ct} {n}" for p in sig.params for ct, n in decl_parts(p.type, p.name)]
        r = sig.returns
        s = None if r.is_void else shape(r)
        if r.is_void:
            ret = "void"
        elif s == "single":
            ret = ctype(r)
        elif s == "array1":
            ret, params = ctype(r.elem) + "*", params + ["int* returnSize"]
        elif s == "array2":
            ret, params = ctype(r.elem.elem) + "**", params + ["int* returnSize", "int** returnColumnSizes"]
        else:
            ret, params = f"struct {entry_name(r)}*", params + ["int* returnSize"]
        return f"{ret} {sig.function}({', '.join(params) or 'void'})"

    def _notes(self, sig: Signature) -> list[str]:
        r = sig.returns
        s = None if r.is_void else shape(r)
        if s == "array1":
            return ["Note: The returned array must be malloced, assume caller calls free()."]
        if s == "array2":
            return [
                "Return an array of arrays of size *returnSize.",
                "The sizes of the arrays are returned as *returnColumnSizes array.",
                "Note: Both returned array and *columnSizes array must be malloced, assume caller calls free().",
            ]
        if s == "map":
            return [f"Return the map as a malloced array of *returnSize struct {entry_name(r)} key/value pairs."]
        if r.kind == "string":
            return ["Note: The returned string must be NUL-terminated (malloced or static)."]
        if r.is_void:
            return [f"Do not return anything, modify {sig.output_param} in-place instead."]
        return []

    def starter(self, sig: Signature) -> str:
        lines: list[str] = []
        if "ListNode" in sig.nodes:
            lines += ["Definition for singly-linked list."] + _LIST_NODE.rstrip("\n").splitlines() + [""]
        if "TreeNode" in sig.nodes:
            lines += ["Definition for a binary tree node."] + _TREE_NODE.rstrip("\n").splitlines() + [""]
        for t in self._collect_entries(sig):
            lines += ["Map entry (provided by the judge)."] + self.entry_source(t).rstrip("\n").splitlines() + [""]
        for sd in struct_order(sig.structs):
            lines += [f"Definition for {sd.name} (provided by the judge)."] + self.struct_source(sd).rstrip("\n").splitlines() + [""]
        lines += self._notes(sig)
        while lines and not lines[-1]:
            lines.pop()
        return f"{block_comment(lines)}{self.prototype(sig)} {{\n    \n}}\n"

    # ---- program -----------------------------------------------------------------------
    def build(self, sig: Signature, code: str) -> dict[str, str]:
        self.check(sig)
        codec = _Codec()
        for sd in struct_order(sig.structs):
            codec.struct_codec(sd)

        body = ["cz_load_input();"]
        args: list[str] = []
        for i, p in enumerate(sig.params):
            name = f"cz_p{i}"
            parts = decl_parts(p.type, name)
            body += [f"{ct} {n} = {'NULL' if ct.endswith('*') else '0'};" if shape(p.type) != "single" else f"{ct} {n};" for ct, n in parts]
            body += codec.read_into(p.type, name)
            args += [n for _, n in parts]
        body.append("cz_end_input();")

        r = sig.returns
        call = f"{sig.function}({', '.join(args)}"
        if r.is_void:
            idx = [p.name for p in sig.params].index(sig.output_param)
            body += [call + ");", codec.write_from(sig.params[idx].type, f"cz_p{idx}")]
        else:
            s = shape(r)
            if s == "single":
                body += [f"{ctype(r)} cz_r = {call});", codec.write_single(r, "cz_r")]
            elif s == "array1":
                body += ["int cz_rSize = 0;", f"{ctype(r.elem)}* cz_r = {call}{', ' if args else ''}&cz_rSize);", codec.write_from(r, "cz_r")]
            elif s == "array2":
                body += [
                    "int cz_rSize = 0;",
                    "int* cz_rColSize = NULL;",
                    f"{ctype(r.elem.elem)}** cz_r = {call}{', ' if args else ''}&cz_rSize, &cz_rColSize);",
                    codec.write_from(r, "cz_r"),
                ]
            else:
                body += ["int cz_rSize = 0;", f"struct {entry_name(r)}* cz_r = {call}{', ' if args else ''}&cz_rSize);", codec.write_from(r, "cz_r")]
        body += ["cz_save_result();", "return 0;"]

        # struct codecs must come before anything that reads/writes structs; C needs prototypes
        functions = list(codec.functions.items())
        prototypes = [src.split("{", 1)[0].strip() + ";" for name, src in functions if src and not name.startswith("cz_ListNode") and not name.startswith("cz_TreeNode")]
        node_blocks = [src for name, src in functions if name in ("cz_ListNode", "cz_TreeNode")]
        others = [src for name, src in functions if src and name not in ("cz_ListNode", "cz_TreeNode")]

        source = "\n".join(
            [
                _HEADERS,
                self.definitions_source(sig),
                f"{self.prototype(sig)};",
                "",
                runtime_source("cz_runtime.h"),
                "\n".join(prototypes),
                "",
                *node_blocks,
                *others,
                "int main(void) {",
                indent("\n".join(body), "    "),
                "}",
                '#line 1 "solution.c"',
                code,
                "",
            ]
        )
        return {"main.c": source}

    def identity(self, sig: Signature) -> str:
        p = sig.params[0]
        s = shape(p.type)
        if s == "single":
            body = f"return {p.name};"
        elif s == "array2":
            body = f"*returnSize = {p.name}Size;\n    *returnColumnSizes = {p.name}ColSize;\n    return {p.name};"
        else:
            body = f"*returnSize = {p.name}Size;\n    return {p.name};"
        return f"{self.prototype(sig)} {{\n    {body}\n}}\n"
