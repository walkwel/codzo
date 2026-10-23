"""codzo Python runtime: JSON <-> native values and the solution driver.

This file is copied next to the generated ``main.py`` inside the sandbox and is also
imported by the judge itself (to compute expected outputs from reference solutions),
so it only uses the standard library and stays compatible with Python 3.8+.

Type descriptors are plain tuples produced by ``codzo.types.Type.descriptor()``:
``("int",)``, ``("array", ("int",))``, ``("map", ("string",), ("long",))``,
``("struct", "Point")``, ``("ListNode",)``, ``("TreeNode",)`` ...
"""

import json
import re
import sys
import threading
import traceback
from collections import deque

RESULT_FILE = "result.json"
SOLUTION_FILE = "solution.py"

EXIT_OK = 0
EXIT_USER_ERROR = 1  # the submission raised / misbehaved
EXIT_INTERNAL = 3  # the driver could not read its input (judge bug)
EXIT_OUTPUT = 4  # the submission returned a value of the wrong shape

_PASSTHROUGH = frozenset(("int", "long", "bool", "char", "string"))


class ListNode:
    def __init__(self, val=0, next=None):
        self.val = val
        self.next = next

    def __repr__(self):
        return "ListNode(%r)" % (self.val,)


class TreeNode:
    def __init__(self, val=0, left=None, right=None):
        self.val = val
        self.left = left
        self.right = right

    def __repr__(self):
        return "TreeNode(%r)" % (self.val,)


class InternalError(Exception):
    """Malformed driver input: a bug in the test data or the judge, not the submission."""


class OutputError(Exception):
    """The submission returned a value that does not fit the declared return type."""


# ------------------------------------------------------------------------------------------
# struct classes
# ------------------------------------------------------------------------------------------
def default_value(t):
    k = t[0]
    if k in ("int", "long"):
        return 0
    if k == "double":
        return 0.0
    if k == "bool":
        return False
    if k in ("char", "string"):
        return ""
    if k in ("array", "list"):
        return []
    if k == "map":
        return {}
    return None


def make_struct_classes(structs):
    """``{name: [(field, descriptor), ...]}`` -> ``{name: class}``."""
    return {name: _struct_class(name, tuple((f, tuple(t)) for f, t in fields)) for name, fields in structs.items()}


def _struct_class(name, fields):
    names = tuple(f for f, _ in fields)

    def __init__(self, *args, **kwargs):
        if len(args) > len(fields):
            raise TypeError("%s() takes at most %d arguments (%d given)" % (name, len(fields), len(args)))
        for i, (fname, ftype) in enumerate(fields):
            if i < len(args):
                value = args[i]
            elif fname in kwargs:
                value = kwargs.pop(fname)
            else:
                value = default_value(ftype)
            setattr(self, fname, value)
        if kwargs:
            raise TypeError("%s() got unexpected field(s): %s" % (name, ", ".join(kwargs)))

    def __repr__(self):
        return "%s(%s)" % (name, ", ".join("%s=%r" % (f, getattr(self, f, None)) for f in names))

    return type(name, (), {"__init__": __init__, "__repr__": __repr__, "_cz_fields": fields})


# ------------------------------------------------------------------------------------------
# JSON -> native
# ------------------------------------------------------------------------------------------
def build_list(values):
    dummy = ListNode()
    cur = dummy
    for v in values:
        cur.next = ListNode(v)
        cur = cur.next
    return dummy.next


def build_tree(values):
    if not values or values[0] is None:
        return None
    root = TreeNode(values[0])
    queue = deque([root])
    i, n = 1, len(values)
    while queue and i < n:
        node = queue.popleft()
        if values[i] is not None:
            node.left = TreeNode(values[i])
            queue.append(node.left)
        i += 1
        if i < n and values[i] is not None:
            node.right = TreeNode(values[i])
            queue.append(node.right)
        i += 1
    return root


def _key_from_json(key, t):
    return int(key) if t[0] in ("int", "long") else key


def from_json(value, t, classes):
    k = t[0]
    if k in _PASSTHROUGH:
        return value
    if k == "double":
        return float(value)
    if k in ("array", "list"):
        elem = t[1]
        if elem[0] in _PASSTHROUGH:
            return value
        if elem[0] == "double":
            return [float(x) for x in value]
        return [from_json(x, elem, classes) for x in value]
    if k == "map":
        return {_key_from_json(key, t[1]): from_json(v, t[2], classes) for key, v in value.items()}
    if k == "ListNode":
        return build_list(value)
    if k == "TreeNode":
        return build_tree(value)
    if k == "struct":
        cls = classes[t[1]]
        obj = cls.__new__(cls)
        for fname, ftype in cls._cz_fields:
            setattr(obj, fname, from_json(value[fname], ftype, classes) if fname in value else default_value(ftype))
        return obj
    raise InternalError("unknown type descriptor %r" % (t,))


# ------------------------------------------------------------------------------------------
# native -> JSON
# ------------------------------------------------------------------------------------------
def _type_name(value):
    return type(value).__name__


def serialize_list(head):
    try:
        slow = fast = head
        while fast is not None and fast.next is not None:
            slow = slow.next
            fast = fast.next.next
            if slow is fast:
                raise OutputError("the returned linked list contains a cycle")
        out = []
        node = head
        while node is not None:
            out.append(node.val)
            node = node.next
        return out
    except AttributeError:
        raise OutputError("expected a ListNode, got %s" % _type_name(head))


def serialize_tree(root):
    if root is None:
        return []
    out, seen = [], set()
    queue = deque([root])
    try:
        while queue:
            node = queue.popleft()
            if node is None:
                out.append(None)
                continue
            if id(node) in seen:
                raise OutputError("the returned tree contains a cycle or a shared node")
            seen.add(id(node))
            out.append(node.val)
            queue.append(node.left)
            queue.append(node.right)
    except AttributeError:
        raise OutputError("expected a TreeNode, got %s" % _type_name(root))
    while out and out[-1] is None:
        out.pop()
    return out


def _key_to_json(key, t):
    k = t[0]
    if k in ("int", "long"):
        if isinstance(key, bool) or not isinstance(key, int):
            raise OutputError("expected integer map keys, got %s" % _type_name(key))
        return str(key)
    if not isinstance(key, str) or (k == "char" and len(key) != 1):
        raise OutputError("expected %s map keys, got %r" % (k, key))
    return key


def to_json(value, t, classes):
    k = t[0]
    if value is None:
        return [] if k in ("ListNode", "TreeNode") else None  # empty list / tree
    if k in ("int", "long"):
        if type(value) is int:
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, int) and not isinstance(value, bool):
            return int(value)
        raise OutputError("expected an integer, got %s" % _type_name(value))
    if k == "double":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise OutputError("expected a number, got %s" % _type_name(value))
        return float(value)
    if k == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        raise OutputError("expected a bool, got %s" % _type_name(value))
    if k == "string":
        if not isinstance(value, str):
            raise OutputError("expected a str, got %s" % _type_name(value))
        return value
    if k == "char":
        if not isinstance(value, str) or len(value) != 1:
            raise OutputError("expected a single character, got %r" % (value,))
        return value
    if k in ("array", "list"):
        if isinstance(value, (str, bytes, dict)):
            raise OutputError("expected a list, got %s" % _type_name(value))
        if not isinstance(value, list):
            try:
                value = list(value)
            except TypeError:
                raise OutputError("expected a list, got %s" % _type_name(value))
        elem = t[1]
        ek = elem[0]
        # fast paths keep 10^6-element results cheap
        if ek in ("int", "long") and all(type(x) is int for x in value):
            return value
        if ek == "string" and all(type(x) is str for x in value):
            return value
        return [to_json(x, elem, classes) for x in value]
    if k == "map":
        if not isinstance(value, dict):
            raise OutputError("expected a dict, got %s" % _type_name(value))
        return {_key_to_json(key, t[1]): to_json(v, t[2], classes) for key, v in value.items()}
    if k == "ListNode":
        return serialize_list(value)
    if k == "TreeNode":
        return serialize_tree(value)
    if k == "struct":
        cls = classes[t[1]]
        out = {}
        for fname, ftype in cls._cz_fields:
            v = value.get(fname) if isinstance(value, dict) else getattr(value, fname, None)
            out[fname] = to_json(v, ftype, classes)
        return out
    raise InternalError("unknown type descriptor %r" % (t,))


def dumps(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


_WS = re.compile(r"[ \t\r\n]*")


def parse_values(text):
    """Parse a stream of whitespace-separated JSON values (one per parameter)."""
    decoder = json.JSONDecoder()
    values = []
    pos = _WS.match(text, 0).end()
    while pos < len(text):
        value, pos = decoder.raw_decode(text, pos)
        values.append(value)
        pos = _WS.match(text, pos).end()
    return values


# ------------------------------------------------------------------------------------------
# user namespace
# ------------------------------------------------------------------------------------------
# What a LeetCode-style Python environment pre-imports for the candidate.
_PRELUDE = (
    "from typing import *\n"
    "import collections, heapq, bisect, math, itertools, functools, operator, string, re, random, sys\n"
    "from collections import deque, defaultdict, Counter, OrderedDict, namedtuple\n"
    "from heapq import heappush, heappop, heapify, heappushpop, heapreplace, nlargest, nsmallest\n"
    "from bisect import bisect_left, bisect_right, insort, insort_left, insort_right\n"
    "from itertools import accumulate, chain, combinations, combinations_with_replacement, count, groupby, islice, permutations, product, zip_longest\n"
    "from functools import cache, cmp_to_key, lru_cache, reduce\n"
    "from math import ceil, comb, factorial, floor, gcd, inf, isqrt, log, log2, sqrt\n"
)


def user_namespace(classes, nodes):
    ns = {"__name__": "solution", "__file__": SOLUTION_FILE}
    exec(_PRELUDE, ns)
    if "ListNode" in nodes:
        ns["ListNode"] = ListNode
    if "TreeNode" in nodes:
        ns["TreeNode"] = TreeNode
    ns.update(classes)
    return ns


def load_solution(source, classes, nodes, filename=SOLUTION_FILE):
    ns = user_namespace(classes, nodes)
    exec(compile(source, filename, "exec"), ns)
    return ns


def invoke(ns, func, params, returns, output_param, classes, input_values):
    """Call ``Solution().<func>`` on JSON-level inputs and return the JSON-level result."""
    if len(input_values) != len(params):
        raise InternalError("expected %d input values, got %d" % (len(params), len(input_values)))
    args = [from_json(v, t, classes) for v, (_, t) in zip(input_values, params)]
    solution = ns.get("Solution")
    if solution is None:
        raise NameError("class Solution is not defined")
    result = getattr(solution(), func)(*args)
    if returns[0] == "void":
        idx = [name for name, _ in params].index(output_param)
        return to_json(args[idx], params[idx][1], classes)
    return to_json(result, returns, classes)


# ------------------------------------------------------------------------------------------
# sandbox entry point
# ------------------------------------------------------------------------------------------
def _format_user_exception(exc):
    frames = [f for f in traceback.extract_tb(exc.__traceback__, limit=-64) if f.filename == SOLUTION_FILE]
    lines = ["Traceback (most recent call last):\n"] if frames else []
    lines += traceback.format_list(frames[-20:])
    lines += traceback.format_exception_only(type(exc), exc)
    return "".join(lines)


def check_syntax(path=SOLUTION_FILE):
    try:
        with open(path, "rb") as f:
            compile(f.read(), SOLUTION_FILE, "exec")
        return EXIT_OK
    except (SyntaxError, ValueError) as e:
        sys.stderr.write("".join(traceback.format_exception_only(type(e), e)))
        return EXIT_USER_ERROR


def _drive(raw, func, params, returns, output_param, classes, nodes):
    try:
        with open(SOLUTION_FILE, "rb") as f:
            source = f.read()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        sys.stderr.write("[codzo] internal error: %s\n" % e)
        return EXIT_INTERNAL
    try:
        ns = load_solution(source, classes, nodes)
    except BaseException as e:  # noqa: B902 - includes SystemExit from top-level code
        sys.stderr.write(_format_user_exception(e))
        return EXIT_USER_ERROR
    try:
        values = parse_values(text)
        if len(values) != len(params):
            raise InternalError("expected %d input values, got %d" % (len(params), len(values)))
    except Exception as e:
        sys.stderr.write("[codzo] internal error: malformed input: %s\n" % e)
        return EXIT_INTERNAL
    try:
        result = invoke(ns, func, params, returns, output_param, classes, values)
        text = dumps(result)
    except OutputError as e:
        sys.stderr.write("[codzo] output error: %s\n" % e)
        return EXIT_OUTPUT
    except InternalError as e:
        sys.stderr.write("[codzo] internal error: %s\n" % e)
        return EXIT_INTERNAL
    except BaseException as e:  # noqa: B902
        sys.stderr.write(_format_user_exception(e))
        return EXIT_USER_ERROR
    with open(RESULT_FILE, "w", encoding="utf-8") as f:
        f.write(text)
    return EXIT_OK


def run(func, params, returns, output_param=None, structs=None, nodes=()):
    """Entry point used by the generated ``main.py``."""
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        sys.exit(check_syntax())
    classes = make_struct_classes(structs or {})
    raw = sys.stdin.buffer.read()  # read before user code runs so it cannot consume the input
    state = {"code": EXIT_INTERNAL}

    def target():
        state["code"] = _drive(raw, func, params, returns, output_param, classes, nodes)

    # deep recursion (DFS on 10^5-node inputs) needs both a high limit and a big C stack
    sys.setrecursionlimit(1000000)
    for mb in (512, 256, 64):  # Linux accepts 512 MB; Windows (local runs) caps it at 256 MB
        try:
            threading.stack_size(mb * 1024 * 1024)
            break
        except (ValueError, RuntimeError):
            continue
    worker = threading.Thread(target=target, name="solution")
    worker.start()
    worker.join()
    try:
        sys.stdout.flush()
    except Exception:
        pass
    sys.exit(state["code"])
