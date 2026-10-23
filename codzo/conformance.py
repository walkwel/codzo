"""Driver conformance: every supported type must round-trip unchanged in every language.

For each type ``T`` a synthetic problem ``echo(x: T) -> T`` is generated, the
per-language identity solution is judged against edge-case values, and the output must
equal the input. This exercises every JSON parser/serializer path of all four drivers.
"""

from __future__ import annotations

from typing import Any

from .problems import Problem, build_problem

STRUCTS = {
    "Point": [{"name": "x", "type": "int"}, {"name": "y", "type": "int"}],
    "Employee": [{"name": "id", "type": "int"}, {"name": "importance", "type": "int"}, {"name": "subordinates", "type": "int[]"}],
    "Profile": [
        {"name": "label", "type": "string"},
        {"name": "score", "type": "double"},
        {"name": "active", "type": "bool"},
        {"name": "grid", "type": "int[][]"},
        {"name": "tags", "type": "map<string,int>"},
        {"name": "head", "type": "ListNode"},
        {"name": "origin", "type": "Point"},
    ],
}

UNICODE = "héllo — 你好 \U0001f600"

CASES: list[tuple[str, list[Any]]] = [
    ("int", [0, -1, 2147483647, -2147483648]),
    ("long", [0, 9223372036854775807, -9223372036854775808, 1234567890123]),
    ("double", [0.0, -1.5, 3.141592653589793, 1e-9, 6.02e23]),
    ("bool", [True, False]),
    ("char", ["a", "Z", " ", '"', "\\"]),
    ("string", ["", "hello", 'quote " and backslash \\', "tab\tnew\nline\r", "ctrl \u0001\u001f", UNICODE]),
    ("int[]", [[], [7], [-2147483648, 0, 2147483647]]),
    ("long[]", [[], [9223372036854775807, -9223372036854775808]]),
    ("double[]", [[], [0.5, -2.25, 1e100]]),
    ("bool[]", [[], [True, False, True]]),
    ("char[]", [[], ["a", "b", "!"]]),
    ("string[]", [[], ["", "a", "b c", UNICODE]]),
    ("int[][]", [[], [[]], [[1, 2], [3], []]]),
    ("char[][]", [[["1", "0"], ["0", "1"]]]),
    ("string[][]", [[["a"], ["b", "c"], []]]),
    ("list<int>", [[], [1, 2, 3]]),
    ("list<long>", [[9223372036854775807]]),
    ("list<string>", [["x", "y"]]),
    ("list<list<int>>", [[], [[1], [2, 3], []]]),
    ("list<list<string>>", [[["eat", "tea"], ["bat"]]]),
    ("list<list<list<int>>>", [[[[1, 2], [3]], []]]),
    ("map<string,int>", [{}, {"a": 1, "b": -2, "": 0}]),
    ("map<int,string>", [{"1": "one", "-5": "minus five"}]),
    ("map<long,long>", [{"9223372036854775807": -1}]),
    ("map<char,int>", [{"a": 1, "z": 26}]),
    ("map<string,double>", [{"pi": 3.14159}]),
    ("map<string,bool>", [{"yes": True, "no": False}]),
    ("map<string,int[]>", [{"evens": [2, 4], "none": []}]),
    ("map<string,Point>", [{"home": {"x": 1, "y": 2}}]),
    ("list<map<string,int>>", [[{"a": 1}, {}]]),
    ("ListNode", [[], [1], [1, 2, 3, -4]]),
    ("ListNode[]", [[], [[1, 2], [], [3]]]),
    ("TreeNode", [[], [1], [1, 2, 3], [1, None, 2, None, 3], [3, 9, 20, None, None, 15, 7], [5, 4, 8, 11, None, 13, 4, 7, 2, None, None, None, 1]]),
    ("TreeNode[]", [[[1, 2], []]]),
    ("Point", [{"x": 3, "y": -4}]),
    ("Point[]", [[], [{"x": 1, "y": 2}, {"x": -3, "y": 4}]]),
    ("list<Point>", [[{"x": 0, "y": 0}]]),
    ("Employee[]", [[{"id": 1, "importance": 5, "subordinates": [2, 3]}, {"id": 2, "importance": 3, "subordinates": []}]]),
    (
        "Profile",
        [
            {
                "label": "r1",
                "score": 0.25,
                "active": True,
                "grid": [[1, 2], [3]],
                "tags": {"k": 1},
                "head": [4, 5],
                "origin": {"x": 1, "y": 1},
            }
        ],
    ),
]


def conformance_problem(type_text: str, values: list[Any]) -> Problem:
    needs_float = "double" in type_text or type_text == "Profile"
    raw = {
        "id": "conformance-" + type_text,
        "title": f"echo {type_text}",
        "function": {"name": "echo", "params": [{"name": "x", "type": type_text}], "returns": type_text},
        "structs": STRUCTS,
        "comparator": {"type": "float", "tolerance": 1e-12} if needs_float else "exact",
        "examples": [{"input": {"x": v}, "output": v} for v in values],
    }
    return build_problem(raw)


def all_problems() -> list[Problem]:
    return [conformance_problem(t, v) for t, v in CASES]
