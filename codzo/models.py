"""Result types returned by the judge (also the API's response schema)."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel


class Verdict(str, Enum):
    ACCEPTED = "ACCEPTED"
    WRONG_ANSWER = "WRONG_ANSWER"
    TIME_LIMIT_EXCEEDED = "TIME_LIMIT_EXCEEDED"
    MEMORY_LIMIT_EXCEEDED = "MEMORY_LIMIT_EXCEEDED"
    OUTPUT_LIMIT_EXCEEDED = "OUTPUT_LIMIT_EXCEEDED"
    RUNTIME_ERROR = "RUNTIME_ERROR"
    COMPILATION_ERROR = "COMPILATION_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    SKIPPED = "SKIPPED"

    @property
    def short(self) -> str:
        return _SHORT[self]


_SHORT = {
    Verdict.ACCEPTED: "AC",
    Verdict.WRONG_ANSWER: "WA",
    Verdict.TIME_LIMIT_EXCEEDED: "TLE",
    Verdict.MEMORY_LIMIT_EXCEEDED: "MLE",
    Verdict.OUTPUT_LIMIT_EXCEEDED: "OLE",
    Verdict.RUNTIME_ERROR: "RE",
    Verdict.COMPILATION_ERROR: "CE",
    Verdict.INTERNAL_ERROR: "IE",
    Verdict.SKIPPED: "SKIP",
}


class TestResult(BaseModel):
    index: int
    name: str
    hidden: bool
    verdict: Verdict
    time_ms: float | None = None  # CPU time
    wall_ms: float | None = None
    memory_kb: int | None = None  # peak
    message: str | None = None
    # previews; only filled for visible tests (or when hidden details are revealed)
    input: str | None = None
    expected: str | None = None
    actual: str | None = None
    stdout: str | None = None
    stderr: str | None = None


class SubmissionResult(BaseModel):
    problem_id: str
    language: str
    mode: str  # "run" (examples / custom input) or "submit" (all tests)
    verdict: Verdict
    passed: int
    total: int
    score: float  # percentage of tests passed
    time_ms: float | None = None  # max CPU time over tests
    memory_kb: int | None = None  # max peak memory over tests
    time_limit_ms: int
    memory_limit_mb: int
    compile_time_ms: float | None = None
    compile_output: str | None = None
    message: str | None = None
    judge_time_ms: float
    tests: list[TestResult]
