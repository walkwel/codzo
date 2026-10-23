"""C++ driver generator (GCC 14, -std=gnu++20).

main.cpp layout::

    #include <bits/stdc++.h>          // first, so the precompiled header is used
    using namespace std;
    <ListNode/TreeNode/struct definitions>
    namespace cz { runtime; generated overloads; template <class S> int run() {...} }
    #line 1 "solution.cpp"
    <candidate code>
    signed main() { return cz::run<Solution>(); }

The driver is a template defined *before* the candidate's code: macros such as
``#define int long long`` cannot break it, and compiler errors in the candidate's code
report the line numbers they typed.
"""

from __future__ import annotations

from ..types import Signature, StructDef, Type, struct_order
from .base import Generator, block_comment, indent, runtime_source

_LIST_NODE = """\
struct ListNode {
    int val;
    ListNode *next;
    ListNode() : val(0), next(nullptr) {}
    ListNode(int x) : val(x), next(nullptr) {}
    ListNode(int x, ListNode *next) : val(x), next(next) {}
};
"""

_TREE_NODE = """\
struct TreeNode {
    int val;
    TreeNode *left;
    TreeNode *right;
    TreeNode() : val(0), left(nullptr), right(nullptr) {}
    TreeNode(int x) : val(x), left(nullptr), right(nullptr) {}
    TreeNode(int x, TreeNode *left, TreeNode *right) : val(x), left(left), right(right) {}
};
"""

_NODE_CODEC = {
    "ListNode": (
        "inline void read(In& in, ListNode*& head);\ninline void write(Out& o, const ListNode* head);\n",
        """\
inline void read(In& in, ListNode*& head) {
    std::vector<int> vals;
    read(in, vals);
    ListNode dummy;
    ListNode* cur = &dummy;
    for (int v : vals) { cur->next = new ListNode(v); cur = cur->next; }
    head = dummy.next;
}
inline void write(Out& o, const ListNode* head) {
    const ListNode* slow = head;
    const ListNode* fast = head;
    while (fast && fast->next) {
        slow = slow->next;
        fast = fast->next->next;
        if (slow == fast) output_error("the returned linked list contains a cycle");
    }
    o.raw('[');
    for (const ListNode* c = head; c; c = c->next) {
        if (c != head) o.raw(',');
        o.integer(c->val);
    }
    o.raw(']');
}
""",
    ),
    "TreeNode": (
        "inline void read(In& in, TreeNode*& root);\ninline void write(Out& o, const TreeNode* root);\n",
        """\
inline void read(In& in, TreeNode*& root) {
    std::vector<std::optional<int>> vals;
    in.expect('[');
    if (!in.accept(']')) {
        do {
            if (in.accept_null()) vals.emplace_back();
            else { int x; read(in, x); vals.emplace_back(x); }
        } while (in.accept(','));
        in.expect(']');
    }
    root = nullptr;
    if (vals.empty() || !vals[0]) return;
    root = new TreeNode(*vals[0]);
    std::deque<TreeNode*> q{root};
    size_t i = 1;
    while (!q.empty() && i < vals.size()) {
        TreeNode* node = q.front();
        q.pop_front();
        if (vals[i]) { node->left = new TreeNode(*vals[i]); q.push_back(node->left); }
        ++i;
        if (i < vals.size() && vals[i]) { node->right = new TreeNode(*vals[i]); q.push_back(node->right); }
        ++i;
    }
}
inline void write(Out& o, const TreeNode* root) {
    std::vector<const TreeNode*> order;
    if (root) {
        std::unordered_set<const TreeNode*> seen{root};
        order.push_back(root);
        for (size_t i = 0; i < order.size(); ++i) {
            const TreeNode* n = order[i];
            if (!n) continue;
            for (const TreeNode* c : {n->left, n->right}) {
                if (c && !seen.insert(c).second) output_error("the returned tree contains a cycle or a shared node");
                order.push_back(c);
            }
        }
    }
    size_t end = order.size();
    while (end > 0 && !order[end - 1]) --end;
    o.raw('[');
    for (size_t i = 0; i < end; ++i) {
        if (i) o.raw(',');
        if (order[i]) o.integer(order[i]->val);
        else o.nul();
    }
    o.raw(']');
}
""",
    ),
}


def ctype(t: Type) -> str:
    k = t.kind
    simple = {"int": "int", "long": "long long", "double": "double", "bool": "bool", "char": "char", "string": "string"}
    if k in simple:
        return simple[k]
    if k in ("array", "list"):
        return f"vector<{ctype(t.elem)}>"
    if k == "map":
        return f"unordered_map<{ctype(t.key)}, {ctype(t.elem)}>"
    if k in ("ListNode", "TreeNode"):
        return f"{k}*"
    if k == "struct":
        return t.name
    return "void"


def param_decl(t: Type, name: str) -> str:
    if t.kind in ("array", "list", "map", "struct"):
        return f"{ctype(t)}& {name}"
    return f"{ctype(t)} {name}"


class CppGenerator(Generator):
    language = "cpp"

    def struct_source(self, sd: StructDef) -> str:
        fields = "".join(f"    {ctype(f.type)} {f.name};\n" for f in sd.fields)
        init = ", ".join(f"{f.name}()" for f in sd.fields)
        params = ", ".join(f"{ctype(f.type)} {f.name}" for f in sd.fields)
        assign = ", ".join(f"{f.name}({f.name})" for f in sd.fields)
        return f"struct {sd.name} {{\n{fields}    {sd.name}() : {init} {{}}\n    {sd.name}({params}) : {assign} {{}}\n}};\n"

    def definitions_source(self, sig: Signature) -> str:
        parts = []
        if "ListNode" in sig.nodes:
            parts.append(_LIST_NODE)
        if "TreeNode" in sig.nodes:
            parts.append(_TREE_NODE)
        parts += [self.struct_source(sd) for sd in struct_order(sig.structs)]
        return "\n".join(parts)

    def signature_line(self, sig: Signature) -> str:
        params = ", ".join(param_decl(p.type, p.name) for p in sig.params)
        return f"{ctype(sig.returns)} {sig.function}({params})"

    def starter(self, sig: Signature) -> str:
        lines: list[str] = []
        if "ListNode" in sig.nodes:
            lines += ["Definition for singly-linked list."] + _LIST_NODE.rstrip("\n").splitlines() + [""]
        if "TreeNode" in sig.nodes:
            lines += ["Definition for a binary tree node."] + _TREE_NODE.rstrip("\n").splitlines() + [""]
        for sd in struct_order(sig.structs):
            lines += [f"Definition for {sd.name} (provided by the judge)."] + self.struct_source(sd).rstrip("\n").splitlines() + [""]
        while lines and not lines[-1]:
            lines.pop()
        return f"{block_comment(lines)}class Solution {{\npublic:\n    {self.signature_line(sig)} {{\n        \n    }}\n}};\n"

    def _struct_codec(self, sd: StructDef) -> tuple[str, str]:
        decl = f"inline void read(In& in, {sd.name}& x);\ninline void write(Out& o, const {sd.name}& x);\n"
        branches = "\n        else ".join(f'if (k == "{f.name}") read(in, x.{f.name});' for f in sd.fields)
        writes = "\n    o.raw(',');\n".join(f'    o.str("{f.name}");\n    o.raw(\':\');\n    write(o, x.{f.name});' for f in sd.fields)
        body = (
            f"inline void read(In& in, {sd.name}& x) {{\n"
            "    in.expect('{');\n    if (in.accept('}')) return;\n    do {\n"
            "        std::string k = in.str();\n        in.expect(':');\n"
            f"        {branches}\n        else in.fail(\"unknown struct field\");\n"
            "    } while (in.accept(','));\n    in.expect('}');\n}\n"
            f"inline void write(Out& o, const {sd.name}& x) {{\n    o.raw('{{');\n{writes}\n    o.raw('}}');\n}}\n"
        )
        return decl, body

    def build(self, sig: Signature, code: str) -> dict[str, str]:
        decls, bodies = [], []
        for node in sig.nodes:
            d, b = _NODE_CODEC[node]
            decls.append(d)
            bodies.append(b)
        for sd in struct_order(sig.structs):
            d, b = self._struct_codec(sd)
            decls.append(d)
            bodies.append(b)

        run = ["In in;"]
        for i, p in enumerate(sig.params):
            run += [f"{ctype(p.type)} p{i}{{}};", f"read(in, p{i});"]
        run += ["in.end();", "S solution;"]
        args = ", ".join(f"p{i}" for i in range(len(sig.params)))
        if sig.returns.is_void:
            idx = [p.name for p in sig.params].index(sig.output_param)
            run += [f"solution.{sig.function}({args});", "Out o;", f"write(o, p{idx});"]
        else:
            run += [f"auto result = solution.{sig.function}({args});", "Out o;", "write(o, result);"]
        run += ["o.save();", "return 0;"]

        source = "\n".join(
            [
                "#include <bits/stdc++.h>",
                "using namespace std;",
                "",
                self.definitions_source(sig),
                runtime_source("cz_runtime.hpp"),
                "namespace cz {",
                "".join(decls),
                "\n".join(bodies),
                "template <class S>",
                "int run() {",
                indent("\n".join(run), "    "),
                "}",
                "}  // namespace cz",
                '#line 1 "solution.cpp"',
                code,
                '#line 1 "codzo_main.cpp"',
                "signed main() { return cz::run<Solution>(); }",
                "",
            ]
        )
        return {"main.cpp": source}

    def identity(self, sig: Signature) -> str:
        return f"class Solution {{\npublic:\n    {self.signature_line(sig)} {{\n        return {sig.params[0].name};\n    }}\n}};\n"
