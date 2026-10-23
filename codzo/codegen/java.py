"""Java driver generator (OpenJDK 21).

Files sent to the sandbox:

* ``Solution.java`` - the candidate's code, prefixed with the usual imports *on its first
  line* so compiler error line numbers match what the candidate typed;
* ``ListNode.java`` / ``TreeNode.java`` / ``<Struct>.java`` - only when the problem uses them;
* ``Cz.java`` - JSON runtime; ``Main.java`` - generated (de)serializers and the entry point.
"""

from __future__ import annotations

from ..types import Signature, StructDef, Type
from .base import Generator, block_comment, indent, runtime_source

USER_IMPORTS = (
    "import java.util.*; import java.util.function.*; import java.util.stream.*; import java.math.*; import java.io.*; "
)

_PRIMS = {
    "int": ("int", "Integer", "readInt", "writeLong"),
    "long": ("long", "Long", "readLong", "writeLong"),
    "double": ("double", "Double", "readDouble", "writeDouble"),
    "bool": ("boolean", "Boolean", "readBool", "writeBool"),
    "char": ("char", "Character", "readChar", "writeChar"),
}

_LIST_NODE = """\
public class ListNode {
    public int val;
    public ListNode next;
    public ListNode() {}
    public ListNode(int val) { this.val = val; }
    public ListNode(int val, ListNode next) { this.val = val; this.next = next; }
}
"""

_TREE_NODE = """\
public class TreeNode {
    public int val;
    public TreeNode left;
    public TreeNode right;
    public TreeNode() {}
    public TreeNode(int val) { this.val = val; }
    public TreeNode(int val, TreeNode left, TreeNode right) { this.val = val; this.left = left; this.right = right; }
}
"""

_MAIN = """\
import java.util.*;

public class Main {{
{helpers}

    static void solve() throws Exception {{
{body}
    }}

    public static void main(String[] args) throws Exception {{
        final Throwable[] failure = new Throwable[1];
        // run on a thread with a 512 MB stack so deep recursion behaves like C/C++
        Thread worker = new Thread(null, () -> {{
            try {{
                solve();
            }} catch (Throwable e) {{
                failure[0] = e;
            }}
        }}, "solution", 1L << 29);
        worker.start();
        worker.join();
        System.out.flush();
        System.exit(Cz.report(failure[0]));
    }}
}}
"""


def jtype(t: Type, boxed: bool = False) -> str:
    k = t.kind
    if k in _PRIMS:
        return _PRIMS[k][1 if boxed else 0]
    if k == "string":
        return "String"
    if k == "array":
        return jtype(t.elem) + "[]"
    if k == "list":
        return f"List<{jtype(t.elem, True)}>"
    if k == "map":
        return f"Map<{jtype(t.key, True)}, {jtype(t.elem, True)}>"
    if k in ("ListNode", "TreeNode"):
        return k
    if k == "struct":
        return t.name
    return "void"


def _new_array(elem: Type) -> str:
    """`new T[0]` for an array whose element Java type may itself be an array."""
    name = jtype(elem)
    base, dims = name, ""
    while base.endswith("[]"):
        base, dims = base[:-2], dims + "[]"
    return f"new {base}[0]{dims}"


class _Codec:
    """Collects the static read/write helper methods a signature needs."""

    def __init__(self) -> None:
        self.methods: dict[str, str] = {}

    def _define(self, name: str, build) -> str:
        if name not in self.methods:
            self.methods[name] = ""  # reserve first: element helpers are defined while building
            self.methods[name] = build()
        return name

    # ---- readers -------------------------------------------------------------------
    def read(self, t: Type) -> str:
        k = t.kind
        if k in _PRIMS:
            return f"in.{_PRIMS[k][2]}()"
        if k == "string":
            return "in.readString()"
        return self._define("r_" + t.mangle(), lambda: self._reader(t)) + "(in)"

    def _seq_loop(self, add: str) -> str:
        return (
            "        if (!in.accept(']')) {\n"
            f"            do {{ {add}; }} while (in.accept(','));\n"
            "            in.expect(']');\n"
            "        }\n"
        )

    def _reader(self, t: Type) -> str:
        name, k, jt = "r_" + t.mangle(), t.kind, jtype(t)
        head = f"    static {jt} {name}(Cz.In in) {{\n"
        if k == "array" and t.elem.kind in ("int", "long", "double"):
            buf = {"int": "IntBuf", "long": "LongBuf", "double": "DoubleBuf"}[t.elem.kind]
            return (
                head + "        if (in.acceptNull()) return null;\n        in.expect('[');\n"
                f"        Cz.{buf} v = new Cz.{buf}();\n" + self._seq_loop(f"v.add({self.read(t.elem)})") + "        return v.toArray();\n    }\n"
            )
        if k == "array" and t.elem.kind in ("bool", "char"):
            prim, box = _PRIMS[t.elem.kind][0], _PRIMS[t.elem.kind][1]
            return (
                head + "        if (in.acceptNull()) return null;\n        in.expect('[');\n"
                f"        ArrayList<{box}> v = new ArrayList<>();\n" + self._seq_loop(f"v.add({self.read(t.elem)})")
                + f"        {prim}[] a = new {prim}[v.size()];\n"
                "        for (int i = 0; i < a.length; i++) a[i] = v.get(i);\n        return a;\n    }\n"
            )
        if k == "array":
            ej = jtype(t.elem)
            return (
                head + "        if (in.acceptNull()) return null;\n        in.expect('[');\n"
                f"        ArrayList<{ej}> v = new ArrayList<>();\n" + self._seq_loop(f"v.add({self.read(t.elem)})")
                + f"        return v.toArray({_new_array(t.elem)});\n    }}\n"
            )
        if k == "list":
            return (
                head + "        if (in.acceptNull()) return null;\n        in.expect('[');\n"
                f"        {jt} v = new ArrayList<>();\n" + self._seq_loop(f"v.add({self.read(t.elem)})") + "        return v;\n    }\n"
            )
        if k == "map":
            key = {"int": "Integer.parseInt(k)", "long": "Long.parseLong(k)", "char": "k.charAt(0)", "string": "k"}[t.key.kind]
            return (
                head + "        if (in.acceptNull()) return null;\n        in.expect('{');\n"
                f"        {jt} m = new HashMap<>();\n"
                "        if (!in.accept('}')) {\n"
                f"            do {{ String k = in.readKey(); m.put({key}, {self.read(t.elem)}); }} while (in.accept(','));\n"
                "            in.expect('}');\n        }\n        return m;\n    }\n"
            )
        if k == "ListNode":
            ints = self.read(Type("array", elem=Type("int")))
            return (
                head + f"        int[] vals = {ints};\n        if (vals == null) return null;\n"
                "        ListNode dummy = new ListNode(0), cur = dummy;\n"
                "        for (int x : vals) { cur.next = new ListNode(x); cur = cur.next; }\n"
                "        return dummy.next;\n    }\n"
            )
        if k == "TreeNode":
            return (
                head + "        in.expect('[');\n        ArrayList<Integer> vals = new ArrayList<>();\n"
                + self._seq_loop("vals.add(in.acceptNull() ? null : in.readInt())")
                + "        if (vals.isEmpty() || vals.get(0) == null) return null;\n"
                "        TreeNode root = new TreeNode(vals.get(0));\n"
                "        ArrayDeque<TreeNode> q = new ArrayDeque<>();\n        q.add(root);\n"
                "        int i = 1;\n"
                "        while (!q.isEmpty() && i < vals.size()) {\n"
                "            TreeNode node = q.poll();\n"
                "            Integer l = vals.get(i++);\n"
                "            if (l != null) { node.left = new TreeNode(l); q.add(node.left); }\n"
                "            if (i < vals.size()) {\n"
                "                Integer r = vals.get(i++);\n"
                "                if (r != null) { node.right = new TreeNode(r); q.add(node.right); }\n"
                "            }\n        }\n        return root;\n    }\n"
            )
        raise AssertionError(t)  # structs are generated by struct_reader

    def struct_reader(self, sd: StructDef) -> None:
        t = Type("struct", name=sd.name)

        def build() -> str:
            cases = "".join(f'                    case "{f.name}": v.{f.name} = {self.read(f.type)}; break;\n' for f in sd.fields)
            return (
                f"    static {sd.name} r_{t.mangle()}(Cz.In in) {{\n"
                f"        if (in.acceptNull()) return null;\n        in.expect('{{');\n        {sd.name} v = new {sd.name}();\n"
                "        if (!in.accept('}')) {\n            do {\n                String k = in.readKey();\n                switch (k) {\n"
                + cases
                + f'                    default: throw new Cz.InternalError("unknown field " + k + " for {sd.name}");\n'
                "                }\n            } while (in.accept(','));\n            in.expect('}');\n        }\n        return v;\n    }\n"
            )

        self._define("r_" + t.mangle(), build)

    # ---- writers -------------------------------------------------------------------
    def write(self, t: Type, expr: str, boxed: bool = False) -> str:
        """A statement writing ``expr`` (of type ``t``) to ``o``."""
        k = t.kind
        if k in _PRIMS:
            if boxed:
                return f"{self._define('wb_' + k, lambda: self._boxed_writer(t))}(o, {expr});"
            return f"o.{_PRIMS[k][3]}({expr});"
        if k == "string":
            return f"o.writeString({expr});"
        return f"{self._define('w_' + t.mangle(), lambda: self._writer(t))}(o, {expr});"

    def _boxed_writer(self, t: Type) -> str:
        box, method = _PRIMS[t.kind][1], _PRIMS[t.kind][3]
        return f"    static void wb_{t.kind}(Cz.Out o, {box} v) {{ if (v == null) o.nul(); else o.{method}(v); }}\n"

    def _writer(self, t: Type) -> str:
        name, k, jt = "w_" + t.mangle(), t.kind, jtype(t)
        head = f"    static void {name}(Cz.Out o, {jt} v) {{\n        if (v == null) {{ o.nul(); return; }}\n"
        if k == "array":
            return (
                head + "        o.raw('[');\n        for (int i = 0; i < v.length; i++) {\n"
                f"            if (i > 0) o.raw(',');\n            {self.write(t.elem, 'v[i]')}\n"
                "        }\n        o.raw(']');\n    }\n"
            )
        if k == "list":
            return (
                head + "        o.raw('[');\n        boolean first = true;\n"
                f"        for ({jtype(t.elem, True)} x : v) {{\n            if (!first) o.raw(',');\n            first = false;\n"
                f"            {self.write(t.elem, 'x', boxed=True)}\n        }}\n        o.raw(']');\n    }}\n"
            )
        if k == "map":
            return (
                head + "        o.raw('{');\n        boolean first = true;\n"
                f"        for (Map.Entry<{jtype(t.key, True)}, {jtype(t.elem, True)}> e : v.entrySet()) {{\n"
                "            if (!first) o.raw(',');\n            first = false;\n"
                "            o.writeString(String.valueOf(e.getKey()));\n            o.raw(':');\n"
                f"            {self.write(t.elem, 'e.getValue()', boxed=True)}\n        }}\n        o.raw('}}');\n    }}\n"
            )
        if k == "ListNode":
            return (
                f"    static void {name}(Cz.Out o, ListNode v) {{\n"
                "        ListNode slow = v, fast = v;\n"
                "        while (fast != null && fast.next != null) {\n"
                "            slow = slow.next;\n            fast = fast.next.next;\n"
                '            if (slow == fast) throw new Cz.OutputError("the returned linked list contains a cycle");\n'
                "        }\n        o.raw('[');\n"
                "        for (ListNode c = v; c != null; c = c.next) { if (c != v) o.raw(','); o.writeLong(c.val); }\n"
                "        o.raw(']');\n    }\n"
            )
        if k == "TreeNode":
            return (
                f"    static void {name}(Cz.Out o, TreeNode v) {{\n"
                "        ArrayList<TreeNode> order = new ArrayList<>();\n"
                "        if (v != null) {\n"
                "            IdentityHashMap<TreeNode, Boolean> seen = new IdentityHashMap<>();\n"
                "            order.add(v);\n            seen.put(v, Boolean.TRUE);\n"
                "            for (int i = 0; i < order.size(); i++) {\n"
                "                TreeNode n = order.get(i);\n                if (n == null) continue;\n"
                "                for (TreeNode c : new TreeNode[] {n.left, n.right}) {\n"
                '                    if (c != null && seen.put(c, Boolean.TRUE) != null) throw new Cz.OutputError("the returned tree contains a cycle or a shared node");\n'
                "                    order.add(c);\n                }\n            }\n        }\n"
                "        int end = order.size();\n        while (end > 0 && order.get(end - 1) == null) end--;\n"
                "        o.raw('[');\n        for (int i = 0; i < end; i++) {\n"
                "            if (i > 0) o.raw(',');\n            TreeNode n = order.get(i);\n"
                "            if (n == null) o.nul(); else o.writeLong(n.val);\n        }\n        o.raw(']');\n    }\n"
            )
        raise AssertionError(t)

    def struct_writer(self, sd: StructDef) -> None:
        t = Type("struct", name=sd.name)

        def build() -> str:
            parts = []
            for i, f in enumerate(sd.fields):
                sep = "        o.raw(',');\n" if i else ""
                parts.append(f'{sep}        o.writeString("{f.name}");\n        o.raw(\':\');\n        {self.write(f.type, "v." + f.name)}\n')
            return (
                f"    static void w_{t.mangle()}(Cz.Out o, {sd.name} v) {{\n        if (v == null) {{ o.nul(); return; }}\n"
                "        o.raw('{');\n" + "".join(parts) + "        o.raw('}');\n    }\n"
            )

        self._define("w_" + t.mangle(), build)


class JavaGenerator(Generator):
    language = "java"

    def signature_line(self, sig: Signature) -> str:
        params = ", ".join(f"{jtype(p.type)} {p.name}" for p in sig.params)
        return f"public {jtype(sig.returns)} {sig.function}({params})"

    def definitions(self, sig: Signature) -> str:
        lines: list[str] = []
        for node, src in (("ListNode", _LIST_NODE), ("TreeNode", _TREE_NODE)):
            if node in sig.nodes:
                title = "singly-linked list" if node == "ListNode" else "a binary tree node"
                lines += [f"Definition for {title}."] + src.rstrip("\n").splitlines() + [""]
        for sd in sig.structs.values():
            lines += [f"Definition for {sd.name} (provided by the judge)."] + self.struct_source(sd).rstrip("\n").splitlines() + [""]
        while lines and not lines[-1]:
            lines.pop()
        return block_comment(lines)

    def starter(self, sig: Signature) -> str:
        return f"{self.definitions(sig)}class Solution {{\n    {self.signature_line(sig)} {{\n        \n    }}\n}}\n"

    def struct_source(self, sd: StructDef) -> str:
        fields = "".join(f"    public {jtype(f.type)} {f.name};\n" for f in sd.fields)
        params = ", ".join(f"{jtype(f.type)} {f.name}" for f in sd.fields)
        assigns = " ".join(f"this.{f.name} = {f.name};" for f in sd.fields)
        return f"public class {sd.name} {{\n{fields}    public {sd.name}() {{}}\n    public {sd.name}({params}) {{ {assigns} }}\n}}\n"

    def build(self, sig: Signature, code: str) -> dict[str, str]:
        codec = _Codec()
        for sd in sig.structs.values():
            codec.struct_reader(sd)
            codec.struct_writer(sd)
        body = ["Cz.In in = Cz.In.stdin();"]
        for i, p in enumerate(sig.params):
            body.append(f"{jtype(p.type)} p{i} = {codec.read(p.type)};")
        body += ["in.end();", "Solution solution = new Solution();"]
        args = ", ".join(f"p{i}" for i in range(len(sig.params)))
        if sig.returns.is_void:
            idx = [p.name for p in sig.params].index(sig.output_param)
            body += [f"solution.{sig.function}({args});", "Cz.Out o = new Cz.Out();", codec.write(sig.params[idx].type, f"p{idx}")]
        else:
            body += [
                f"{jtype(sig.returns)} result = solution.{sig.function}({args});",
                "Cz.Out o = new Cz.Out();",
                codec.write(sig.returns, "result"),
            ]
        body.append('o.save("result.json");')
        main = _MAIN.format(helpers="\n".join(codec.methods.values()).rstrip("\n"), body=indent("\n".join(body), " " * 8))

        files = {"Main.java": main, "Cz.java": runtime_source("Cz.java"), "Solution.java": USER_IMPORTS + code}
        if "ListNode" in sig.nodes:
            files["ListNode.java"] = _LIST_NODE
        if "TreeNode" in sig.nodes:
            files["TreeNode.java"] = _TREE_NODE
        for sd in sig.structs.values():
            files[f"{sd.name}.java"] = "import java.util.*;\n\n" + self.struct_source(sd)
        return files

    def identity(self, sig: Signature) -> str:
        return f"class Solution {{\n    {self.signature_line(sig)} {{\n        return {sig.params[0].name};\n    }}\n}}\n"
