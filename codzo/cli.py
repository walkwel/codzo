"""Command line interface: ``python -m codzo <command>`` (see README)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from . import codegen
from .config import Settings
from .conformance import all_problems
from .judge import Judge
from .languages import EXTENSIONS, LANGUAGES, ENV
from .models import SubmissionResult, Verdict
from .problems import Problem, ProblemStore
from .sandbox import GoJudge, SandboxError

# solution file name prefix -> verdict the self-test expects
EXPECTED_BY_PREFIX = {
    "accepted": Verdict.ACCEPTED,
    "wrong_answer": Verdict.WRONG_ANSWER,
    "time_limit": Verdict.TIME_LIMIT_EXCEEDED,
    "memory_limit": Verdict.MEMORY_LIMIT_EXCEEDED,
    "runtime_error": Verdict.RUNTIME_ERROR,
    "compile_error": Verdict.COMPILATION_ERROR,
}


def _store(settings: Settings) -> ProblemStore:
    return ProblemStore(settings.problems_dir)


def _lang_from_path(path: Path, explicit: str | None) -> str:
    if explicit:
        return explicit
    ext = path.suffix.lstrip(".").lower()
    if ext not in EXTENSIONS:
        raise SystemExit(f"cannot infer the language of {path.name}; pass --lang {{{','.join(LANGUAGES)}}}")
    return EXTENSIONS[ext]


def _expected_verdict(path: Path) -> Verdict | None:
    stem = path.stem.lower()
    for prefix, verdict in EXPECTED_BY_PREFIX.items():
        if stem == prefix or stem.startswith(prefix + "_"):
            return verdict
    return None


def _print_result(res: SubmissionResult, verbose: bool = True) -> None:
    print(f"verdict : {res.verdict.value}" + (f"  ({res.message})" if res.message else ""))
    print(f"passed  : {res.passed}/{res.total}  score {res.score:.1f}%")
    print(f"limits  : {res.time_limit_ms} ms, {res.memory_limit_mb} MB   max used: {res.time_ms} ms, {res.memory_kb} KB")
    print(f"timing  : compile {res.compile_time_ms} ms, judge total {res.judge_time_ms} ms")
    if res.compile_output:
        print("compiler output:\n" + res.compile_output)
    if not verbose:
        return
    for t in res.tests:
        tag = "hidden " if t.hidden else "visible"
        line = f"  #{t.index:<3} {t.name:<28} {tag} {t.verdict.short:<4} {t.time_ms or 0:>8.1f} ms {((t.memory_kb or 0) / 1024):>7.1f} MB"
        print(line + (f"  {t.message.splitlines()[0][:110]}" if t.message else ""))
        if t.verdict is not Verdict.ACCEPTED and not t.hidden:
            for label in ("input", "expected", "actual", "stdout", "stderr"):
                value = getattr(t, label)
                if value:
                    print(f"        {label}: {value[:600]}")


# ------------------------------------------------------------------------------------------
def cmd_problems(args, settings: Settings) -> int:
    store = _store(settings)
    print(f"{'id':<34} {'difficulty':<10} {'category':<26} {'tests':>9}  languages")
    for p in store.list():
        tests = f"{len(p.examples)}+{len(p.hidden)}"
        langs = ",".join(p.languages) + (f" (no {','.join(p.unsupported)})" if p.unsupported else "")
        print(f"{p.id:<34} {p.difficulty:<10} {p.category:<26} {tests:>9}  {langs}")
    return 0


def cmd_show(args, settings: Settings) -> int:
    p = _store(settings).get(args.problem)
    sig = p.signature
    print(f"# {p.title}  [{p.difficulty} / {p.category}]\n")
    print(p.statement.strip() + "\n")
    print("signature:", sig.function + "(" + ", ".join(f"{x.name}: {x.type}" for x in sig.params) + f") -> {sig.returns}")
    print(f"comparator: {p.comparator.type}   limits: {p.limits.time_ms} ms (C/C++), {p.limits.memory_mb} MB")
    for lang in p.languages:
        t, m = p.limits.for_language(LANGUAGES[lang])
        print(f"  {lang:<7} {t} ms / {m} MB")
    for ex in p.examples:
        print(f"\n{ex.name}:\n  input:\n    " + ex.read_input().strip().replace("\n", "\n    ") + f"\n  output: {json.dumps(ex.expected())}")
    return 0


def cmd_template(args, settings: Settings) -> int:
    p = _store(settings).get(args.problem)
    print(codegen.starter_code(p.signature, args.lang), end="")
    return 0


def cmd_submit(args, settings: Settings) -> int:
    p = _store(settings).get(args.problem)
    path = Path(args.file)
    lang = _lang_from_path(path, args.lang)
    custom = json.loads(args.custom) if args.custom else None
    if isinstance(custom, dict):
        custom = [custom]

    async def go() -> SubmissionResult:
        async with GoJudge(settings.sandbox_url, settings.sandbox_token) as sandbox:
            return await Judge(sandbox, settings).judge(
                p, lang, path.read_text(encoding="utf-8"), mode=args.mode, custom_inputs=custom, stop_on_failure=args.stop_on_failure, reveal_hidden=args.reveal
            )

    res = asyncio.run(go())
    if args.json:
        print(res.model_dump_json(indent=2))
    else:
        print(f"{p.id} / {lang} / {path.name}")
        _print_result(res)
    return 0 if res.verdict is Verdict.ACCEPTED else 1


def cmd_selftest(args, settings: Settings) -> int:
    store = _store(settings)
    problems = [store.get(pid) for pid in args.problem] if args.problem else store.list()
    jobs: list[tuple[Problem, str, Path, Verdict]] = []
    for p in problems:
        sol_dir = p.directory / "solutions"
        for path in sorted(sol_dir.glob("*")) if sol_dir.is_dir() else []:
            expected = _expected_verdict(path)
            ext = path.suffix.lstrip(".")
            if expected is None or ext not in EXTENSIONS:
                continue
            lang = EXTENSIONS[ext]
            if args.lang and lang not in args.lang:
                continue
            if not p.supports(lang):
                continue
            jobs.append((p, lang, path, expected))
    if not jobs:
        print("no solutions matched")
        return 1

    async def go() -> list[tuple[Problem, str, Path, Verdict, SubmissionResult | Exception, float]]:
        async with GoJudge(settings.sandbox_url, settings.sandbox_token) as sandbox:
            judge = Judge(sandbox, settings)
            gate = asyncio.Semaphore(args.jobs)
            out = []

            async def one(job):
                p, lang, path, expected = job
                async with gate:
                    t0 = time.perf_counter()
                    try:
                        res: SubmissionResult | Exception = await judge.judge(p, lang, path.read_text(encoding="utf-8"), mode="submit", reveal_hidden=True)
                    except Exception as e:  # noqa: BLE001 - reported as a failure
                        res = e
                    elapsed = time.perf_counter() - t0
                ok = isinstance(res, SubmissionResult) and res.verdict is expected
                status = "PASS" if ok else "FAIL"
                if isinstance(res, SubmissionResult):
                    detail = f"{res.verdict.short:<4} {res.passed:>3}/{res.total:<3} max {res.time_ms or 0:>7.1f} ms {((res.memory_kb or 0) / 1024):>6.1f} MB"
                else:
                    detail = f"ERROR {type(res).__name__}: {res}"
                print(f"[{status}] {p.id:<32} {lang:<7} {path.name:<28} expect {expected.short:<4} got {detail}  ({elapsed:.1f}s)", flush=True)
                if not ok and args.verbose and isinstance(res, SubmissionResult):
                    _print_result(res)
                out.append((p, lang, path, expected, res, elapsed))

            await asyncio.gather(*(one(j) for j in jobs))
            return out

    started = time.perf_counter()
    results = asyncio.run(go())
    failures = [r for r in results if not (isinstance(r[4], SubmissionResult) and r[4].verdict is r[3])]

    # matrix of accepted solutions: problem x language
    langs = [lang for lang in LANGUAGES if not args.lang or lang in args.lang]
    print("\naccepted-solution matrix (max CPU ms per test):")
    print(f"  {'problem':<32}" + "".join(f"{lang:>12}" for lang in langs))
    for p in problems:
        cells = []
        for lang in langs:
            match = [r for r in results if r[0].id == p.id and r[1] == lang and r[3] is Verdict.ACCEPTED]
            if not p.supports(lang):
                cells.append("n/a")
            elif not match:
                cells.append("-")
            else:
                res = match[0][4]
                cells.append(f"{res.time_ms:.0f}ms" if isinstance(res, SubmissionResult) and res.verdict is Verdict.ACCEPTED else "FAIL")
        print(f"  {p.id:<32}" + "".join(f"{c:>12}" for c in cells))
    print(f"\n{len(results) - len(failures)}/{len(results)} self-test runs behaved as expected in {time.perf_counter() - started:.1f}s")
    return 1 if failures else 0


def cmd_conformance(args, settings: Settings) -> int:
    problems = all_problems()
    langs = args.lang or list(LANGUAGES)

    async def go():
        async with GoJudge(settings.sandbox_url, settings.sandbox_token) as sandbox:
            judge = Judge(sandbox, settings)
            gate = asyncio.Semaphore(args.jobs)

            async def one(p: Problem, lang: str):
                if not p.supports(lang):
                    return p, lang, None
                async with gate:
                    code = codegen.identity_solution(p.signature, lang)
                    try:
                        return p, lang, await judge.judge(p, lang, code, mode="run", reveal_hidden=True)
                    except Exception as e:  # noqa: BLE001
                        return p, lang, e

            return await asyncio.gather(*(one(p, lang) for p in problems for lang in langs))

    results = asyncio.run(go())
    failures = 0
    print(f"{'type':<26}" + "".join(f"{lang:>9}" for lang in langs))
    for p in problems:
        cells = []
        for lang in langs:
            res = next(r for q, l, r in results if q is p and l == lang)
            if res is None:
                cells.append("n/a")
            elif isinstance(res, SubmissionResult) and res.verdict is Verdict.ACCEPTED:
                cells.append("ok")
            else:
                failures += 1
                cells.append("FAIL")
        print(f"{p.title[5:]:<26}" + "".join(f"{c:>9}" for c in cells))
    for p, lang, res in results:
        if res is None or (isinstance(res, SubmissionResult) and res.verdict is Verdict.ACCEPTED):
            continue
        print(f"\n--- {p.title} [{lang}]")
        if isinstance(res, Exception):
            print(f"{type(res).__name__}: {res}")
        else:
            _print_result(res)
    print(f"\n{'all types round-trip in every language' if not failures else f'{failures} failures'}")
    return 1 if failures else 0


def cmd_gen(args, settings: Settings) -> int:
    from .testgen import generate_tests

    store = _store(settings)
    ids = [p.id for p in store.list()] if args.all else args.problem
    if not ids:
        raise SystemExit("name problems to generate or pass --all")
    for pid in ids:
        p = store.get(pid)
        if not (p.directory / "gen.py").exists():
            print(f"{pid}: no gen.py, skipped")
            continue
        t0 = time.perf_counter()
        files = generate_tests(p, seed=args.seed)
        print(f"{pid}: wrote {len(files)} tests in {time.perf_counter() - t0:.1f}s")
    return 0


def cmd_versions(args, settings: Settings) -> int:
    script = "gcc --version | head -n1; g++ --version | head -n1; java -version 2>&1 | head -n1; python3 --version"

    async def go():
        async with GoJudge(settings.sandbox_url, settings.sandbox_token) as sandbox:
            info = await sandbox.version()
            rr = await sandbox.run(
                {
                    "args": ["/bin/sh", "-c", script],
                    "env": list(ENV),
                    "files": [{"content": ""}, {"name": "stdout", "max": 1 << 16}, {"name": "stderr", "max": 1 << 16}],
                    "cpuLimit": 10**10,
                    "memoryLimit": 512 << 20,
                    "procLimit": 32,
                    "copyOut": ["stdout", "stderr"],
                }
            )
            return info, rr

    info, rr = asyncio.run(go())
    print(f"go-judge {info.get('buildVersion')} ({info.get('goVersion')}, {info.get('os')}/{info.get('platform')})")
    print(rr.files.get("stdout", "").strip())
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="codzo", description="codzo judge core")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("problems", help="list seeded problems")
    s = sub.add_parser("show", help="print a problem statement, signature and examples")
    s.add_argument("problem")
    s = sub.add_parser("template", help="print the starter code for a language")
    s.add_argument("problem")
    s.add_argument("lang", choices=list(LANGUAGES))

    s = sub.add_parser("submit", help="judge a solution file")
    s.add_argument("problem")
    s.add_argument("file")
    s.add_argument("--lang", choices=list(LANGUAGES))
    s.add_argument("--mode", choices=["run", "submit"], default="submit", help="run = examples only, submit = all tests")
    s.add_argument("--custom", help='JSON object (or list) of custom inputs, e.g. \'{"nums":[1,2],"target":3}\'')
    s.add_argument("--stop-on-failure", action="store_true")
    s.add_argument("--reveal", action="store_true", help="show details of hidden tests")
    s.add_argument("--json", action="store_true", help="print the raw result JSON")

    s = sub.add_parser("selftest", help="judge every solutions/* file and check the expected verdicts")
    s.add_argument("--problem", action="append", help="limit to a problem (repeatable)")
    s.add_argument("--lang", action="append", choices=list(LANGUAGES), help="limit to a language (repeatable)")
    s.add_argument("--jobs", type=int, default=3, help="submissions judged concurrently")
    s.add_argument("-v", "--verbose", action="store_true")

    s = sub.add_parser("conformance", help="round-trip every supported type through every language's driver")
    s.add_argument("--lang", action="append", choices=list(LANGUAGES))
    s.add_argument("--jobs", type=int, default=4)

    s = sub.add_parser("gen", help="(re)generate hidden tests from gen.py + the Python reference")
    s.add_argument("problem", nargs="*")
    s.add_argument("--all", action="store_true")
    s.add_argument("--seed", type=int)

    sub.add_parser("versions", help="show go-judge and compiler versions inside the sandbox")

    args = parser.parse_args(argv)
    settings = Settings.from_env()
    handler = {
        "problems": cmd_problems,
        "show": cmd_show,
        "template": cmd_template,
        "submit": cmd_submit,
        "selftest": cmd_selftest,
        "conformance": cmd_conformance,
        "gen": cmd_gen,
        "versions": cmd_versions,
    }[args.command]
    try:
        return handler(args, settings)
    except SandboxError as e:
        print(f"sandbox error: {e}\nIs the sandbox running?  docker compose up -d sandbox", file=sys.stderr)
        return 2
    except (KeyError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
