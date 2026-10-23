"""Async client for the go-judge REST API (https://docs.goj.ac/api)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx


class SandboxError(RuntimeError):
    """go-judge is unreachable or rejected the request (not the submission's fault)."""


@dataclass
class RunResult:
    status: str  # Accepted | Time Limit Exceeded | Memory Limit Exceeded | Output Limit Exceeded |
    # File Error | Nonzero Exit Status | Signalled | Dangerous Syscall | Internal Error
    exit_status: int
    time_ns: int  # CPU time (cgroup)
    memory_bytes: int  # peak memory
    run_time_ns: int  # wall clock
    files: dict[str, str] = field(default_factory=dict)
    file_ids: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    file_errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def time_ms(self) -> float:
        return round(self.time_ns / 1e6, 1)

    @property
    def wall_ms(self) -> float:
        return round(self.run_time_ns / 1e6, 1)

    @property
    def memory_kb(self) -> int:
        return self.memory_bytes // 1024

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "RunResult":
        return cls(
            status=data.get("status", "Internal Error"),
            exit_status=int(data.get("exitStatus", 0)),
            time_ns=int(data.get("time", 0)),
            memory_bytes=int(data.get("memory", 0)),
            run_time_ns=int(data.get("runTime", 0)),
            files=data.get("files") or {},
            file_ids=data.get("fileIds") or {},
            error=data.get("error"),
            file_errors=data.get("fileError") or [],
        )


class GoJudge:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 300.0):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.base_url = base_url
        self._client = httpx.AsyncClient(base_url=base_url, headers=headers, timeout=httpx.Timeout(timeout, connect=10.0))

    async def __aenter__(self) -> "GoJudge":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise SandboxError(f"cannot reach go-judge at {self.base_url}: {e}") from e
        if response.status_code >= 400:
            raise SandboxError(f"go-judge {method} {path} -> HTTP {response.status_code}: {response.text[:300]}")
        return response

    async def version(self) -> dict[str, Any]:
        return (await self._request("GET", "/version")).json()

    async def run(self, cmd: dict[str, Any]) -> RunResult:
        response = await self._request("POST", "/run", json={"cmd": [cmd]})
        results = response.json()
        if not isinstance(results, list) or not results:
            raise SandboxError(f"unexpected go-judge response: {response.text[:300]}")
        return RunResult.from_json(results[0])

    async def delete_file(self, file_id: str) -> None:
        try:
            await self._client.delete(f"/file/{file_id}")
        except httpx.HTTPError:
            pass  # go-judge's -file-timeout garbage-collects anything we fail to delete
