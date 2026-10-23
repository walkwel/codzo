"""Runtime settings, read from CODZO_* environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # go-judge REST endpoint and optional `-auth-token`
    sandbox_url: str = "http://127.0.0.1:5050"
    sandbox_token: str | None = None
    # where problem folders live on this machine
    problems_dir: Path = PROJECT_ROOT / "problems"
    # where the same folder is mounted inside the sandbox container. When set, hidden test
    # inputs are streamed by go-judge from disk instead of being sent over HTTP. Empty
    # string disables this (inputs are then sent inline, e.g. for a remote sandbox).
    sandbox_problems_dir: str | None = "/problems"
    # max concurrent compile/run steps this process sends to the sandbox
    max_parallel_runs: int = 4
    # include hidden test input/expected/output in API responses (admin/debug only)
    reveal_hidden: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        sandbox_problems = env.get("CODZO_SANDBOX_PROBLEMS_DIR", cls.sandbox_problems_dir)
        return cls(
            sandbox_url=env.get("CODZO_SANDBOX_URL", cls.sandbox_url).rstrip("/"),
            sandbox_token=env.get("CODZO_SANDBOX_TOKEN") or None,
            problems_dir=Path(env.get("CODZO_PROBLEMS_DIR", str(cls.problems_dir))).resolve(),
            sandbox_problems_dir=sandbox_problems or None,
            max_parallel_runs=max(1, int(env.get("CODZO_MAX_PARALLEL_RUNS", cls.max_parallel_runs))),
            reveal_hidden=_bool(env.get("CODZO_REVEAL_HIDDEN"), cls.reveal_hidden),
        )
