"""Hidden-test generation: a problem's ``gen.py`` yields inputs, the Python reference
solution (``solutions/accepted.py``) produces the expected outputs.

``gen.py`` contract::

    SEED = 1234                       # optional, makes the test set reproducible

    def generate(rng: random.Random):
        yield "small-edge", {"nums": [1, 2], "target": 3}
        yield "max-n", {...}            # JSON-level values (ListNode/TreeNode as lists)

The reference runs in-process (it is trusted code) through the same ``cz_runtime``
conversions the sandbox driver uses, so expected outputs match what drivers emit.
"""

from __future__ import annotations

import importlib.util
import random
import sys
import threading
from pathlib import Path
from typing import Any

from .codegen.python import struct_descriptors
from .codegen.runtime import cz_runtime
from .problems import Problem, dump_json, serialize_input
from .types import validate_value


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _with_big_stack(fn, *args):
    """Run fn on a thread with a deep recursion budget (reference solutions may recurse)."""
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["value"] = fn(*args)
        except BaseException as e:  # noqa: B902 - re-raised in the caller
            box["error"] = e

    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(1_000_000)
    old_size = threading.stack_size()
    for mb in (512, 256, 64):  # Windows caps thread stacks at 256 MB
        try:
            threading.stack_size(mb * 1024 * 1024)
            break
        except ValueError:
            continue
    try:
        t = threading.Thread(target=target)
        t.start()
        t.join()
    finally:
        threading.stack_size(old_size)
        sys.setrecursionlimit(old_limit)
    if "error" in box:
        raise box["error"]
    return box["value"]


def generate_tests(problem: Problem, seed: int | None = None, log=print) -> list[Path]:
    if problem.directory is None:
        raise ValueError("problem has no directory")
    gen_path = problem.directory / "gen.py"
    ref_path = problem.directory / "solutions" / "accepted.py"
    if not gen_path.exists():
        raise FileNotFoundError(f"{gen_path} not found")
    if not ref_path.exists():
        raise FileNotFoundError(f"{ref_path} (Python reference solution) not found")

    module = _load_module(gen_path, f"codzo_gen_{problem.id.replace('-', '_')}")
    rng = random.Random(seed if seed is not None else getattr(module, "SEED", 20261015))
    sig = problem.signature
    params = [(p.name, p.type.descriptor()) for p in sig.params]
    classes = cz_runtime.make_struct_classes(struct_descriptors(sig))
    ns = cz_runtime.load_solution(ref_path.read_text(encoding="utf-8"), classes, sig.nodes, filename=str(ref_path))

    tests_dir = problem.directory / "tests"
    tests_dir.mkdir(exist_ok=True)
    for old in list(tests_dir.glob("*.in")) + list(tests_dir.glob("*.out")):
        old.unlink()

    written = []
    for i, (label, args) in enumerate(module.generate(rng), 1):
        text = serialize_input(sig, args)  # validates against the signature
        # re-parse so a reference that mutates its input cannot change what we store
        values = cz_runtime.parse_values(text)
        expected = _with_big_stack(cz_runtime.invoke, ns, sig.function, params, sig.returns.descriptor(), sig.output_param, classes, values)
        validate_value(expected, sig.result_type, sig.structs, "reference output")
        name = f"{i:03d}-{label}"
        (tests_dir / f"{name}.in").write_bytes(text.encode("utf-8"))
        (tests_dir / f"{name}.out").write_bytes((dump_json(expected) + "\n").encode("utf-8"))
        size = len(text)
        log(f"  {problem.id}/{name}: input {size / 1024:.1f} KB")
        written.append(tests_dir / f"{name}.in")
    return written
