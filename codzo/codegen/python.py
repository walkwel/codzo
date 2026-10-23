"""Python driver generator (CPython 3.13 in the sandbox)."""

from __future__ import annotations

from ..types import Signature, Type
from .base import Generator, block_comment, runtime_source

_MAIN = """\
import cz_runtime

cz_runtime.run(
    func={func!r},
    params={params!r},
    returns={returns!r},
    output_param={output_param!r},
    structs={structs!r},
    nodes={nodes!r},
)
"""


def hint(t: Type) -> str:
    k = t.kind
    if k in ("int", "long"):
        return "int"
    if k == "double":
        return "float"
    if k == "bool":
        return "bool"
    if k in ("char", "string"):
        return "str"
    if k in ("array", "list"):
        return f"List[{hint(t.elem)}]"
    if k == "map":
        return f"Dict[{hint(t.key)}, {hint(t.elem)}]"
    if k in ("ListNode", "TreeNode"):
        return f"Optional[{k}]"
    if k == "struct":
        return t.name
    return "None"


def _default_literal(t: Type) -> str:
    return {"int": "0", "long": "0", "double": "0.0", "bool": "False", "char": '""', "string": '""'}.get(t.kind, "None")


def struct_descriptors(sig: Signature) -> dict:
    return {name: [(f.name, f.type.descriptor()) for f in sd.fields] for name, sd in sig.structs.items()}


class PythonGenerator(Generator):
    language = "python"

    def definitions(self, sig: Signature) -> str:
        lines: list[str] = []
        if "ListNode" in sig.nodes:
            lines += [
                "Definition for singly-linked list.",
                "class ListNode:",
                "    def __init__(self, val=0, next=None):",
                "        self.val = val",
                "        self.next = next",
                "",
            ]
        if "TreeNode" in sig.nodes:
            lines += [
                "Definition for a binary tree node.",
                "class TreeNode:",
                "    def __init__(self, val=0, left=None, right=None):",
                "        self.val = val",
                "        self.left = left",
                "        self.right = right",
                "",
            ]
        for sd in sig.structs.values():
            args = ", ".join(f"{f.name}: {hint(f.type)} = {_default_literal(f.type)}" for f in sd.fields)
            lines += [f"Definition for {sd.name} (provided by the judge).", f"class {sd.name}:", f"    def __init__(self, {args}):"]
            lines += [f"        self.{f.name} = {f.name}" for f in sd.fields]
            lines.append("")
        while lines and not lines[-1]:
            lines.pop()
        return block_comment(lines, "py")

    def starter(self, sig: Signature) -> str:
        params = "".join(f", {p.name}: {hint(p.type)}" for p in sig.params)
        out = self.definitions(sig)
        out += "class Solution:\n"
        out += f"    def {sig.function}(self{params}) -> {hint(sig.returns)}:\n"
        if sig.returns.is_void:
            out += f'        """\n        Do not return anything, modify {sig.output_param} in-place instead.\n        """\n'
        out += "        pass\n"
        return out

    def build(self, sig: Signature, code: str) -> dict[str, str]:
        main = _MAIN.format(
            func=sig.function,
            params=[(p.name, p.type.descriptor()) for p in sig.params],
            returns=sig.returns.descriptor(),
            output_param=sig.output_param,
            structs=struct_descriptors(sig),
            nodes=sig.nodes,
        )
        return {"main.py": main, "solution.py": code, "cz_runtime.py": runtime_source("cz_runtime.py")}

    def identity(self, sig: Signature) -> str:
        names = ", ".join(p.name for p in sig.params)
        return f"class Solution:\n    def {sig.function}(self, {names}):\n        return {sig.params[0].name}\n"
