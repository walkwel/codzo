"""Judging a submission: compile once, run every test case in a fresh sandbox, compare.

Flow for one submission::

    signature + candidate code --codegen--> program files (driver + runtime + solution)
    go-judge /run  compile step      -> artifacts cached in go-judge (copyOutCached)
    go-judge /run  x N test cases    -> fresh container per test, artifacts copied in by id,
                                        stdin streamed from the test file, result.json copied out
    compare(expected, result.json)   -> per-test verdict -> overall verdict / score
"""

from __future__ import annotations

import asyncio
import json
import posixpath
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import codegen
from .compare import compare
from .config import Settings
from .languages import ENV, LANGUAGES, Language, get_language
from .models import SubmissionResult, TestResult, Verdict
from .problems import Problem, TestCase, parse_input, serialize_input
from .sandbox import GoJudge, RunResult, SandboxError

STDOUT_MAX = 4 << 20  # candidate's own prints; exceeding it is Output Limit Exceeded
STDERR_MAX = 1 << 20
RESULT_MAX = 64 << 20  # result.json produced by the driver
PREVIEW_CHARS = 4000
COMPILE_CPU_MS, COMPILE_WALL_MS, COMPILE_MEMORY_MB, COMPILE_PROCS = 20_000, 40_000, 1024, 64

# runtimes report allocation failure themselves instead of being killed by the cgroup
MLE_MARKERS = ("java.lang.OutOfMemoryError", "MemoryError", "std::bad_alloc", "[codzo] out of memory")
SIGNALS = {
    4: "SIGILL (illegal instruction)",
    6: "SIGABRT (aborted: failed assertion or uncaught exception)",
    7: "SIGBUS (bus error)",
    8: "SIGFPE (arithmetic error, e.g. integer division by zero)",
    9: "SIGKILL (killed)",
    11: "SIGSEGV (segmentation fault: invalid memory access or stack overflow)",
    25: "SIGXFSZ (output file too large)",
}
# reference solution used to compute expected output for custom inputs, fastest first
REFERENCE_ORDER = ("cpp", "c", "java", "python")


@dataclass
class Compiled:
    file_ids: dict[str, str]
    time_ms: float
    output: str


class CompilationFailed(Exception):
    def __init__(self, output: str, time_ms: float | None = None):
        super().__init__(output)
        self.output = output
        self.time_ms = time_ms


def _preview(text: str | None, limit: int = PREVIEW_CHARS) -> str | None:
    if text is None:
        return None
    return text if len(text) <= limit else text[:limit] + f"\n... ({len(text) - limit} more characters)"


def _tail(text: str, limit: int = 2000) -> str:
    text = text.strip()
    return text if len(text) <= limit else "..." + text[-limit:]


class Judge:
    def __init__(self, sandbox: GoJudge, settings: Settings):
        self.sandbox = sandbox
        self.settings = settings
        self._slots = asyncio.Semaphore(settings.max_parallel_runs)

    # ---- public API ---------------------------------------------------------------------
    async def judge(
        self,
        problem: Problem,
        language: str,
        code: str,
        *,
        mode: str = "submit",
        custom_inputs: list[dict[str, Any]] | None = None,
        stop_on_failure: bool = False,
        reveal_hidden: bool | None = None,
    ) -> SubmissionResult:
        started = time.perf_counter()
        lang = get_language(language)
        if not problem.supports(lang.id):
            reason = problem.unsupported.get(lang.id, "not enabled for this problem")
            raise ValueError(f"{problem.id} is not available in {lang.id}: {reason}")
        reveal = self.settings.reveal_hidden if reveal_hidden is None else reveal_hidden
        time_ms, memory_mb = problem.limits.for_language(lang)

        if custom_inputs:
            mode = "run"
            tests = await self._custom_tests(problem, custom_inputs)
        elif mode == "run":
            tests = list(problem.examples)
        elif mode == "submit":
            tests = problem.tests
        else:
            raise ValueError("mode must be 'run' or 'submit'")

        def result(verdict: Verdict, results: list[TestResult], **extra: Any) -> SubmissionResult:
            ran = [r for r in results if r.verdict is not Verdict.SKIPPED]
            passed = sum(r.verdict is Verdict.ACCEPTED for r in results)
            return SubmissionResult(
                problem_id=problem.id,
                language=lang.id,
                mode=mode,
                verdict=verdict,
                passed=passed,
                total=len(tests),
                score=round(100.0 * passed / len(tests), 2) if tests else 0.0,
                time_ms=max((r.time_ms or 0 for r in ran), default=None),
                memory_kb=max((r.memory_kb or 0 for r in ran), default=None),
                time_limit_ms=time_ms,
                memory_limit_mb=memory_mb,
                judge_time_ms=round((time.perf_counter() - started) * 1000, 1),
                tests=results,
                **extra,
            )

        try:
            compiled = await self.compile(problem, lang, code)
        except CompilationFailed as e:
            return result(Verdict.COMPILATION_ERROR, [], compile_output=_tail(e.output, 16000), compile_time_ms=e.time_ms, message="Compilation failed")
        try:
            results = await self._run_tests(problem, lang, compiled, tests, time_ms, memory_mb, stop_on_failure, reveal)
        finally:
            await self._release(compiled)

        verdict, message = self._overall(results)
        return result(verdict, results, compile_output=compiled.output or None, compile_time_ms=compiled.time_ms, message=message)

    async def compile(self, problem: Problem, lang: Language, code: str) -> Compiled:
        files = codegen.build_program(problem.signature, lang.id, code)
        cmd = {
            "args": list(lang.compile_cmd),
            "env": list(ENV),
            "files": [{"content": ""}, {"name": "stdout", "max": 1 << 20}, {"name": "stderr", "max": 1 << 20}],
            "cpuLimit": COMPILE_CPU_MS * 1_000_000,
            "clockLimit": COMPILE_WALL_MS * 1_000_000,
            "memoryLimit": COMPILE_MEMORY_MB << 20,
            "procLimit": COMPILE_PROCS,
            "copyIn": {name: {"content": text} for name, text in files.items()},
            "copyOut": ["stdout", "stderr"],
            "copyOutCached": list(lang.artifacts),
        }
        async with self._slots:
            rr = await self.sandbox.run(cmd)
        output = "\n".join(x for x in (rr.files.get("stderr", "").strip(), rr.files.get("stdout", "").strip()) if x)
        if rr.status == "Accepted" and set(lang.artifacts) <= set(rr.file_ids):
            return Compiled(rr.file_ids, rr.time_ms, output)
        await asyncio.gather(*(self.sandbox.delete_file(fid) for fid in rr.file_ids.values()))
        if rr.status == "Time Limit Exceeded":
            raise CompilationFailed("Compilation timed out", rr.time_ms)
        if rr.status in ("Nonzero Exit Status", "Signalled", "Memory Limit Exceeded", "Output Limit Exceeded"):
            raise CompilationFailed(output or f"compiler failed ({rr.status})", rr.time_ms)
        raise SandboxError(f"compile step failed: {rr.status} {rr.error or ''} {rr.file_errors or ''}".strip())

    # ---- internals ----------------------------------------------------------------------
    async def _release(self, compiled: Compiled) -> None:
        await asyncio.gather(*(self.sandbox.delete_file(fid) for fid in compiled.file_ids.values()))

    def _stdin(self, problem: Problem, tc: TestCase) -> dict[str, str]:
        """Stream big hidden inputs straight from the sandbox's read-only problems mount."""
        if tc.input_path is not None and self.settings.sandbox_problems_dir:
            try:
                rel = Path(tc.input_path).resolve().relative_to(self.settings.problems_dir)
                return {"src": posixpath.join(self.settings.sandbox_problems_dir, *rel.parts)}
            except ValueError:
                pass
        return {"content": tc.read_input()}

    async def execute(self, problem: Problem, lang: Language, compiled: Compiled, tc: TestCase, time_ms: int, memory_mb: int) -> RunResult:
        async with self._slots:
            return await self.sandbox.run(self._run_cmd(problem, lang, compiled, tc, time_ms, memory_mb))

    def _run_cmd(self, problem: Problem, lang: Language, compiled: Compiled, tc: TestCase, time_ms: int, memory_mb: int) -> dict[str, Any]:
        sandbox_mb = memory_mb + lang.memory_extra_mb
        return {
            "args": lang.run_args(memory_mb),
            "env": list(ENV),
            "files": [self._stdin(problem, tc), {"name": "stdout", "max": STDOUT_MAX}, {"name": "stderr", "max": STDERR_MAX}],
            "cpuLimit": time_ms * 1_000_000,
            "clockLimit": (time_ms * 3 + 1000) * 1_000_000,
            "memoryLimit": sandbox_mb << 20,
            "stackLimit": sandbox_mb << 20,
            "procLimit": lang.proc_limit,
            "copyIn": {name: {"fileId": fid} for name, fid in compiled.file_ids.items()},
            "copyOut": ["stdout", "stderr", "result.json?"],
            "copyOutMax": RESULT_MAX,
        }

    async def _run_tests(self, problem, lang, compiled, tests, time_ms, memory_mb, stop_on_failure, reveal) -> list[TestResult]:
        results: list[TestResult | None] = [None] * len(tests)
        failed = False

        async def one(i: int, tc: TestCase) -> None:
            nonlocal failed
            async with self._slots:  # tests queue here in order; check for failures once admitted
                if stop_on_failure and failed:
                    results[i] = TestResult(index=i + 1, name=tc.name, hidden=tc.hidden, verdict=Verdict.SKIPPED)
                    return
                rr = await self.sandbox.run(self._run_cmd(problem, lang, compiled, tc, time_ms, memory_mb))
            tr = await asyncio.to_thread(self._evaluate, problem, tc, i, rr, time_ms, memory_mb, lang, reveal)
            results[i] = tr
            if tr.verdict is not Verdict.ACCEPTED:
                failed = True

        await asyncio.gather(*(one(i, tc) for i, tc in enumerate(tests)))
        return [r for r in results if r is not None]

    def _evaluate(self, problem: Problem, tc: TestCase, index: int, rr: RunResult, time_ms: int, memory_mb: int, lang: Language, reveal: bool) -> TestResult:
        verdict, message, actual_text = self._classify(problem, tc, rr, time_ms, memory_mb, lang)
        tr = TestResult(
            index=index + 1,
            name=tc.name,
            hidden=tc.hidden,
            verdict=verdict,
            time_ms=rr.time_ms,
            wall_ms=rr.wall_ms,
            memory_kb=rr.memory_kb,
            message=message,
        )
        if tc.hidden and not reveal:
            # Anything derived from the candidate's output could leak hidden test data.
            tr.message = self._generic_message(verdict, rr, time_ms, memory_mb)
            return tr
        tr.input = _preview(tc.read_input())
        if tc.has_expected:
            tr.expected = _preview(json.dumps(tc.expected(), ensure_ascii=False, separators=(",", ":")))
        tr.actual = _preview(actual_text)
        tr.stdout = _preview(rr.files.get("stdout") or None)
        tr.stderr = _preview(rr.files.get("stderr") or None)
        return tr

    @staticmethod
    def _generic_message(verdict: Verdict, rr: RunResult, time_ms: int, memory_mb: int) -> str | None:
        if verdict is Verdict.TIME_LIMIT_EXCEEDED:
            return f"exceeded the {time_ms} ms time limit"
        if verdict is Verdict.MEMORY_LIMIT_EXCEEDED:
            return f"exceeded the {memory_mb} MB memory limit"
        if verdict is Verdict.RUNTIME_ERROR and rr.status == "Signalled":
            return SIGNALS.get(rr.exit_status, f"killed by signal {rr.exit_status}")
        if verdict is Verdict.RUNTIME_ERROR:
            return "runtime error (details hidden for hidden tests)"
        if verdict is Verdict.WRONG_ANSWER:
            return "wrong answer (details hidden for hidden tests)"
        if verdict is Verdict.INTERNAL_ERROR:
            return "internal judge error"
        return None

    def _classify(self, problem: Problem, tc: TestCase, rr: RunResult, time_ms: int, memory_mb: int, lang: Language) -> tuple[Verdict, str | None, str | None]:
        status, stderr = rr.status, rr.files.get("stderr", "")
        if status == "Accepted":
            raw = rr.files.get("result.json")
            if raw is None:
                return Verdict.RUNTIME_ERROR, "the program exited without returning a result (did it call exit()?)", None
            try:
                actual = json.loads(raw)
            except ValueError:
                return Verdict.RUNTIME_ERROR, "the driver's result file was corrupted", _preview(raw, 200)
            if not tc.has_expected:
                return Verdict.ACCEPTED, None, raw
            ok, diff = compare(tc.expected(), actual, problem.comparator, inputs=lambda: parse_input(problem.signature, tc.read_input()))
            return (Verdict.ACCEPTED, None, raw) if ok else (Verdict.WRONG_ANSWER, diff, raw)
        if status == "Time Limit Exceeded":
            if rr.time_ns >= time_ms * 1_000_000:
                return Verdict.TIME_LIMIT_EXCEEDED, f"exceeded the {time_ms} ms CPU time limit", None
            return Verdict.TIME_LIMIT_EXCEEDED, "exceeded the wall-clock limit (blocked on input or sleeping?)", None
        if status == "Memory Limit Exceeded":
            return Verdict.MEMORY_LIMIT_EXCEEDED, f"exceeded the {memory_mb} MB memory limit", None
        if status == "Output Limit Exceeded":
            return Verdict.OUTPUT_LIMIT_EXCEEDED, f"printed more than {STDOUT_MAX >> 20} MB to stdout/stderr", None
        if any(marker in stderr for marker in MLE_MARKERS):
            return Verdict.MEMORY_LIMIT_EXCEEDED, f"ran out of memory (limit {memory_mb} MB): {_tail(stderr, 500)}", None
        if status == "Nonzero Exit Status":
            if rr.exit_status == 3 and "[codzo] internal error" in stderr:
                return Verdict.INTERNAL_ERROR, _tail(stderr), None
            if rr.exit_status == 4 and "[codzo] output error" in stderr:
                return Verdict.RUNTIME_ERROR, _tail(stderr.replace("[codzo] output error: ", "invalid return value: ")), None
            return Verdict.RUNTIME_ERROR, _tail(stderr) or f"exited with code {rr.exit_status}", None
        if status == "Signalled":
            if rr.memory_bytes >= ((memory_mb + lang.memory_extra_mb) << 20) * 0.97:
                return Verdict.MEMORY_LIMIT_EXCEEDED, f"exceeded the {memory_mb} MB memory limit", None
            msg = SIGNALS.get(rr.exit_status, f"killed by signal {rr.exit_status}")
            return Verdict.RUNTIME_ERROR, msg + (f"\n{_tail(stderr)}" if stderr.strip() else ""), None
        if status == "Dangerous Syscall":
            return Verdict.RUNTIME_ERROR, "the program made a system call that is not allowed in the sandbox", None
        return Verdict.INTERNAL_ERROR, f"sandbox status {status!r} {rr.error or ''} {rr.file_errors or ''}".strip(), None

    @staticmethod
    def _overall(results: list[TestResult]) -> tuple[Verdict, str | None]:
        internal = [r for r in results if r.verdict is Verdict.INTERNAL_ERROR]
        if internal:
            return Verdict.INTERNAL_ERROR, f"internal error on test {internal[0].index}"
        for r in results:
            if r.verdict not in (Verdict.ACCEPTED, Verdict.SKIPPED):
                where = f"test {r.index}" + (" (hidden)" if r.hidden else f" ({r.name})")
                return r.verdict, f"{r.verdict.value.replace('_', ' ').title()} on {where}"
        return Verdict.ACCEPTED, None

    # ---- custom input ---------------------------------------------------------------
    @staticmethod
    def reference_solution(problem: Problem) -> tuple[Language, str] | None:
        if problem.directory is None:
            return None
        for lang_id in REFERENCE_ORDER:
            lang = LANGUAGES[lang_id]
            path = problem.directory / "solutions" / f"accepted.{lang.extension}"
            if problem.supports(lang_id) and path.exists():
                return lang, path.read_text(encoding="utf-8")
        return None

    async def _custom_tests(self, problem: Problem, custom_inputs: list[dict[str, Any]]) -> list[TestCase]:
        tests = [TestCase(f"custom-{i}", hidden=False, input_text=serialize_input(problem.signature, args)) for i, args in enumerate(custom_inputs, 1)]
        ref = self.reference_solution(problem)
        if ref is None:
            raise ValueError("this problem has no reference solution, so custom inputs cannot be checked")
        lang, code = ref
        try:
            compiled = await self.compile(problem, lang, code)
        except CompilationFailed as e:
            raise SandboxError(f"reference solution does not compile: {e.output[:500]}") from e
        time_ms, memory_mb = problem.limits.for_language(lang)
        try:
            runs = await asyncio.gather(*(self.execute(problem, lang, compiled, tc, time_ms * 2, memory_mb) for tc in tests))
        finally:
            await self._release(compiled)
        for tc, rr in zip(tests, runs):
            if rr.status != "Accepted" or "result.json" not in rr.files:
                raise ValueError(f"{tc.name}: the reference solution failed on this input ({rr.status}); check that it respects the problem's constraints")
            tc.expected_value = json.loads(rr.files["result.json"])
        return tests


async def judge_once(settings: Settings, problem: Problem, language: str, code: str, **kwargs: Any) -> SubmissionResult:
    """One-shot helper for scripts: open a sandbox client, judge, close."""
    async with GoJudge(settings.sandbox_url, settings.sandbox_token) as sandbox:
        return await Judge(sandbox, settings).judge(problem, language, code, **kwargs)
