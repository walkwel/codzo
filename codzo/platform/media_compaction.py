"""Background compression of proctoring snapshots.

Every interval (15 minutes by default) one API process starts an independent,
low-priority child process (``python -m codzo.platform.media_compaction``) that
re-encodes the snapshots stored since the last run: camera and identity photos at
a lower JPEG quality, screen captures scaled to at most 1024 px wide (still
legible). The API process only waits for it; candidates' requests never share its
CPU time, memory or database transactions.

Safety, in order of importance:

- An original file is replaced only by a fully written, decoded and verified
  smaller image, atomically (``os.replace``), while its database row is locked
  and still unprocessed, so a clean-up that deletes snapshots at the same moment
  wins cleanly and no orphan file is left behind. Undecodable files are never
  touched.
- Every re-encoded file carries a JPEG comment marker: a crash between replacing
  a file and recording it in the database never leads to a second, lossy
  re-encode.
- Before starting, and between small batches, the server's load is checked (CPU,
  memory, database response time). A busy server stops the run at once; the next
  run starts only when the server is quiet again.
- Any error (an exception, a timeout, an unsupported server such as a missing
  image library, an unreadable media folder, a failed verification) stops the run
  and halts the task: no further runs until an administrator resumes it from the
  live monitor, where the reason is shown.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import io
import json
import logging
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, text, update

from ..config import PROJECT_ROOT
from .database import Database, MaintenanceTask, ProctorMedia, maintenance_state, now
from .security import require_admin

router = APIRouter(prefix="/api/platform")
logger = logging.getLogger(__name__)

TASK = "media_compaction"
# JPEG comment (COM segment) written into every re-encoded snapshot.
MARKER = b"walkwel-compressed-v1"
GOOD_ENDINGS = {"complete", "budget", "busy"}
SLOW_FILE_SECONDS = 20.0
SLOW_DATABASE_SECONDS = 2.0


class CompactionError(RuntimeError):
    """Stops the run and halts the task (the reason is shown to administrators)."""


# ---------------------------------------------------------------- settings

def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return min(maximum, max(minimum, value))


def _env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name, "").strip().lower()
    if not value:
        return default
    return value not in {"0", "off", "false", "no"}


def settings() -> dict[str, Any]:
    return {
        "enabled": _env_flag("CODZO_MEDIA_COMPACTION", True),
        "interval_seconds": 60 * _env_int("CODZO_MEDIA_COMPACTION_INTERVAL_MINUTES", 15, 1, 1440),
        "run_seconds": 60 * _env_int("CODZO_MEDIA_COMPACTION_MAX_RUN_MINUTES", 10, 1, 120),
        "start_delay_seconds": _env_int("CODZO_MEDIA_COMPACTION_START_DELAY_SECONDS", 120, 0, 3600),
        "max_cpu": _env_int("CODZO_MEDIA_COMPACTION_MAX_CPU", 75, 5, 100),
        "max_memory": _env_int("CODZO_MEDIA_COMPACTION_MAX_MEMORY", 92, 5, 100),
        "halt_on_load": _env_flag("CODZO_MEDIA_COMPACTION_HALT_ON_LOAD", False),
        "quality": _env_int("CODZO_MEDIA_COMPACTION_QUALITY", 55, 30, 90),
        "screen_width": _env_int("CODZO_MEDIA_COMPACTION_SCREEN_WIDTH", 1024, 640, 4096),
        "min_age_seconds": _env_int("CODZO_MEDIA_COMPACTION_MIN_AGE_SECONDS", 120, 0, 86400),
        "batch": _env_int("CODZO_MEDIA_COMPACTION_BATCH", 40, 1, 500),
        # Keep a re-encoded file only when it saves at least this share of the original.
        "min_saving": 0.1,
    }


def pillow_available() -> bool:
    return importlib.util.find_spec("PIL") is not None


# ---------------------------------------------------------------- server load

def _cpu_times() -> tuple[int, int] | None:
    """(idle, total) processor time since boot, where the platform reports it."""
    if sys.platform.startswith("linux"):
        with open("/proc/stat", encoding="ascii") as handle:
            values = [int(value) for value in handle.readline().split()[1:]]
        return values[3] + (values[4] if len(values) > 4 else 0), sum(values)
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        value = lambda t: (t.dwHighDateTime << 32) | t.dwLowDateTime  # noqa: E731
        return value(idle), value(kernel) + value(user)  # kernel time includes idle time
    return None


def cpu_percent(window: float = 0.3) -> float | None:
    """System-wide CPU use over a short window (load average where nothing better exists)."""
    first = _cpu_times()
    if first is None:
        try:
            return min(100.0, 100.0 * os.getloadavg()[0] / (os.cpu_count() or 1))
        except (OSError, AttributeError):
            return None
    time.sleep(window)
    second = _cpu_times()
    total = second[1] - first[1]
    if total <= 0:
        return 0.0
    return max(0.0, min(100.0, 100.0 * (1 - (second[0] - first[0]) / total)))


def memory_percent() -> float | None:
    if sys.platform.startswith("linux"):
        info = {}
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                info[key] = int(rest.split()[0])
        if info.get("MemTotal") and "MemAvailable" in info:
            return 100.0 * (1 - info["MemAvailable"] / info["MemTotal"])
        return None
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
                       [(name, ctypes.c_ulonglong) for name in ("total", "available", "page_total", "page_available",
                                                                "virtual_total", "virtual_available", "extended")]
        status = MemoryStatus()
        status.length = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return float(status.load)
    return None


def busy_reason(config: dict[str, Any], database: Database | None = None) -> str | None:
    """Why the server is too busy for background work right now (None: it is quiet)."""
    cpu = cpu_percent()
    if cpu is not None and cpu > config["max_cpu"]:
        return f"the server's CPU is {cpu:.0f}% busy (compression runs below {config['max_cpu']}%)"
    memory = memory_percent()
    if memory is not None and memory > config["max_memory"]:
        return f"the server's memory is {memory:.0f}% used (compression runs below {config['max_memory']}%)"
    if database is not None:
        started = time.perf_counter()
        with database.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        latency = time.perf_counter() - started
        if latency > 1.0:
            return f"the database took {latency:.1f} s to answer"
    return None


# ---------------------------------------------------------------- one image

def is_marked(data: bytes) -> bool:
    return MARKER in data[:256]


def mark(jpeg: bytes) -> bytes:
    """Insert the COM marker segment right after the JPEG start-of-image marker."""
    return jpeg[:2] + b"\xff\xfe" + (len(MARKER) + 2).to_bytes(2, "big") + MARKER + jpeg[2:]


def verify(jpeg: bytes) -> tuple[int, int]:
    """The checks uploads pass (JPEG start and end markers), plus a full decode."""
    from PIL import Image
    if not (jpeg.startswith(b"\xff\xd8\xff") and jpeg.rstrip(b"\x00").endswith(b"\xff\xd9")):
        raise CompactionError("a re-encoded snapshot failed verification (JPEG markers)")
    with Image.open(io.BytesIO(jpeg)) as image:
        image.load()
        if image.format != "JPEG" or not image.width or not image.height:
            raise CompactionError("a re-encoded snapshot failed verification (decoding)")
        return image.size


def recompress(data: bytes, kind: str, config: dict[str, Any]) -> bytes:
    """A re-encoded, verified, marked copy. Raises ValueError/OSError for an
    undecodable original (which is then left exactly as it is)."""
    from PIL import Image
    with Image.open(io.BytesIO(data)) as original:
        if original.format != "JPEG":
            raise ValueError("not a JPEG image")
        original.load()
        image = original
        width, height = image.size
        if kind == "screen" and width > config["screen_width"]:
            image = image.resize((config["screen_width"], max(1, round(height * config["screen_width"] / width))), Image.LANCZOS)
        if image.mode != "RGB":
            image = image.convert("RGB")
        out = io.BytesIO()
        image.save(out, "JPEG", quality=config["quality"], optimize=True)
    encoded = mark(out.getvalue())
    verify(encoded)
    return encoded


def self_test(config: dict[str, Any]) -> None:
    """Encode and decode a generated image with the real pipeline first, so a
    broken image library halts the task instead of skipping every snapshot."""
    try:
        from PIL import Image
        image = Image.linear_gradient("L").convert("RGB").resize((1280, 720))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=90)
        size = verify(recompress(buffer.getvalue(), "screen", config))
    except CompactionError:
        raise
    except Exception as exc:
        raise CompactionError(f"the image library failed its self-test: {type(exc).__name__}: {exc}") from exc
    if size[0] != config["screen_width"]:
        raise CompactionError("the image library failed its self-test (resizing)")


# ---------------------------------------------------------------- one run (child process)

class _Busy(Exception):
    """Raised inside a run to end it the way a busy server does."""


def staging_folder(root: Path) -> Path:
    """Re-encoded files are written here first (same volume, so os.replace is atomic)."""
    return root / ".compaction" / "staging"


def _temporary(root: Path) -> Path:
    return staging_folder(root) / f"{uuid.uuid4().hex}.jpg"


def _write_durably(path: Path, data: bytes) -> None:
    with open(path, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def run_compaction(database: Database, root: Path, config: dict[str, Any], *, budget_seconds: float,
                   load_check: Callable[..., str | None] = busy_reason, pause: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Process unprocessed snapshots oldest first until done, the time budget ends or
    the server gets busy. Raises CompactionError (or anything else) on failures."""
    root = root.resolve()
    if not root.is_dir() or not os.access(root, os.R_OK | os.W_OK):
        raise CompactionError(f"the snapshot folder is not readable and writable: {root}")
    # Leftovers of a run that was stopped mid-batch: never referenced by any snapshot.
    staging = staging_folder(root)
    staging.mkdir(parents=True, exist_ok=True)
    for leftover in staging.glob("*.jpg"):
        leftover.unlink(missing_ok=True)
    self_test(config)
    stats = {"processed": 0, "compressed": 0, "skipped": 0, "unreadable": 0, "in_use": 0, "removed": 0,
             "bytes_before": 0, "bytes_after": 0}
    deadline = time.monotonic() + budget_seconds
    cutoff = now() - config["min_age_seconds"]
    position: tuple[float, str] | None = None  # keyset: files left for a later run are not revisited
    while True:
        if time.monotonic() >= deadline:
            return {"status": "budget", "reason": "the time allowed for one run ended; the next run continues", **stats}
        reason = load_check(config, database)
        if reason:
            return {"status": "busy", "reason": reason, **stats}
        with database.sessions() as db:
            query = (select(ProctorMedia.id, ProctorMedia.path, ProctorMedia.kind, ProctorMedia.size, ProctorMedia.created_at)
                     .where(ProctorMedia.compressed_at.is_(None), ProctorMedia.created_at <= cutoff))
            if position is not None:
                query = query.where((ProctorMedia.created_at > position[0])
                                    | ((ProctorMedia.created_at == position[0]) & (ProctorMedia.id > position[1])))
            rows = db.execute(query.order_by(ProctorMedia.created_at, ProctorMedia.id).limit(config["batch"])).all()
        if not rows:
            return {"status": "complete", "reason": "", **stats}
        position = (rows[-1].created_at, rows[-1].id)
        started = time.monotonic()
        prepared: list[dict[str, Any]] = []
        try:
            for row in rows:
                prepared.append(_prepare(root, row, config))
            _commit(database, prepared, stats)
        except _Busy as exc:
            return {"status": "busy", "reason": str(exc), **stats}
        finally:
            for item in prepared:
                if item.get("temporary"):
                    item["temporary"].unlink(missing_ok=True)
        failures = sum(item["outcome"] == "unreadable" for item in prepared)
        if len(prepared) >= 10 and failures == len(prepared):
            raise CompactionError(f"none of {len(prepared)} snapshots in a row could be decoded; stopping to be safe")
        # A duty cycle of about a third keeps this a background job even on a small server.
        pause(min(5.0, max(0.2, 2 * (time.monotonic() - started))))


def _prepare(root: Path, row, config) -> dict[str, Any]:
    """Read, re-encode and stage one snapshot next to the original (nothing replaced yet)."""
    item = {"row": row, "outcome": "unreadable", "data": None, "temporary": None, "path": None}
    path = (root / row.path).resolve()
    if root not in path.parents:
        return item  # never touch anything outside the snapshot folder
    item["path"] = path
    started = time.monotonic()
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        item["outcome"] = "missing"
        return item
    except PermissionError:
        item["outcome"] = "in_use"  # open elsewhere right now (Windows); tried again next run
        return item
    if is_marked(data):
        item.update(outcome="already", data=data)
        return item
    try:
        encoded = recompress(data, row.kind, config)
    except CompactionError:
        raise
    except (ValueError, OSError, SyntaxError):
        return item  # undecodable original: left exactly as it is
    if time.monotonic() - started > SLOW_FILE_SECONDS:
        raise CompactionError(f"compressing one snapshot took more than {SLOW_FILE_SECONDS:.0f} seconds; the server may be overloaded")
    if len(encoded) > len(data) * (1 - config["min_saving"]):
        item["outcome"] = "not_worth"
        return item
    temporary = _temporary(root)
    _write_durably(temporary, encoded)
    item.update(outcome="compressed", data=encoded, temporary=temporary)
    return item


def _commit(database: Database, prepared: list[dict[str, Any]], stats: dict[str, int]) -> None:
    """Record a batch and swap in its files, one savepoint per snapshot."""
    started = time.monotonic()
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        for item in prepared:
            row, outcome = item["row"], item["outcome"]
            unprocessed = (ProctorMedia.id == row.id) & ProctorMedia.compressed_at.is_(None)
            stats["processed"] += outcome != "in_use"
            if outcome == "in_use":
                stats["in_use"] += 1
                continue
            if outcome in {"missing", "unreadable", "not_worth"}:
                stats["unreadable" if outcome == "unreadable" else "skipped"] += 1
                db.execute(update(ProctorMedia).where(unprocessed).values(compressed_at=now(), original_size=row.size))
                continue
            if outcome == "already":
                # Re-encoded by an earlier run that stopped before recording it.
                stats["skipped"] += 1
                db.execute(update(ProctorMedia).where(unprocessed).values(compressed_at=now(), size=len(item["data"]), original_size=row.size))
                continue
            savepoint = db.begin_nested()
            try:
                changed = db.execute(update(ProctorMedia).where(unprocessed).values(
                    compressed_at=now(), original_size=row.size, size=len(item["data"]))).rowcount
                if changed != 1:
                    savepoint.rollback()  # deleted by a clean-up meanwhile: nothing to replace
                    stats["removed"] += 1
                    continue
                os.replace(item["temporary"], item["path"])
                item["temporary"] = None
                savepoint.commit()
                stats["compressed"] += 1
                stats["bytes_before"] += row.size
                stats["bytes_after"] += len(item["data"])
            except PermissionError:
                savepoint.rollback()  # the file is open elsewhere (Windows); tried again next run
                stats["in_use"] += 1
                stats["processed"] -= 1
            except BaseException:
                savepoint.rollback()
                raise
    if time.monotonic() - started > SLOW_DATABASE_SECONDS:
        raise _Busy(f"the database took {time.monotonic() - started:.1f} s to record a batch")


def _lower_priority() -> None:
    if hasattr(os, "nice"):
        try:
            os.nice(10)
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    """Entry point of the child process: one run, one JSON line on stdout."""
    parser = argparse.ArgumentParser(description="Compress stored proctoring snapshots once.")
    parser.add_argument("--budget", type=float, default=540, help="seconds this run may work")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    _lower_priority()
    started = time.monotonic()
    try:
        if not pillow_available():
            result = {"status": "unsupported", "reason": "the image library (Pillow) is not installed on this server"}
        else:
            from .proctoring import media_root
            database = Database()
            try:
                result = run_compaction(database, media_root(), settings(), budget_seconds=args.budget)
            finally:
                database.close()
    except CompactionError as exc:
        result = {"status": "error", "reason": str(exc)}
    except Exception as exc:  # anything unexpected halts the task
        logger.exception("Snapshot compression failed")
        result = {"status": "error", "reason": f"{type(exc).__name__}: {str(exc)[:300]}"}
    result["seconds"] = round(time.monotonic() - started, 1)
    print(json.dumps(result), flush=True)
    return 0 if result["status"] in GOOD_ENDINGS else 1


# ---------------------------------------------------------------- scheduler (API process)

def _state(db) -> MaintenanceTask:
    return maintenance_state(db, TASK)


class MediaCompactor:
    """Starts the child process on schedule; one API process at a time (database lease)."""

    def __init__(self, app, *, command: list[str] | None = None):
        self.app = app
        self.owner = uuid.uuid4().hex
        self.command = command or [sys.executable, "-m", "codzo.platform.media_compaction"]
        self.task: asyncio.Task | None = None
        self.process: subprocess.Popen | None = None

    @property
    def database(self) -> Database:
        return self.app.state.platform

    def start(self) -> None:
        if settings()["enabled"]:
            self.task = asyncio.create_task(self.loop(), name="media-compaction")

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        process = self.process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, 5)
            except subprocess.TimeoutExpired:
                process.kill()

    async def loop(self) -> None:
        await asyncio.sleep(settings()["start_delay_seconds"])
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Snapshot compression scheduler could not complete a check")
            await asyncio.sleep(15)

    async def tick(self) -> dict[str, Any] | None:
        """Run once if a run is due and nothing stops it; returns the run's result."""
        config = settings()
        if not await asyncio.to_thread(self.claim, config):
            return None
        try:
            reason = await asyncio.to_thread(busy_reason, config, self.database)
            result = {"status": "busy", "reason": reason} if reason else await self.run_child(config)
        except BaseException as exc:
            result = {"status": "error", "reason": f"{type(exc).__name__}: {str(exc)[:300]}"}
            if isinstance(exc, asyncio.CancelledError):
                await asyncio.to_thread(self.release, config, {**result, "status": "stopped", "reason": "the server stopped"}, False)
                raise
        halt = result.get("status") not in GOOD_ENDINGS or (result.get("status") == "busy" and config["halt_on_load"])
        await asyncio.to_thread(self.release, config, result, halt)
        return result

    def claim(self, config: dict[str, Any]) -> bool:
        with self.database.sessions.begin() as db:
            if self.database.is_sqlite:
                db.execute(text("BEGIN IMMEDIATE"))
            state = _state(db)
            timestamp = now()
            if not state.enabled or state.halted_at or (state.lease_until and state.lease_until > timestamp):
                return False
            if state.next_run_at and state.next_run_at > timestamp:
                return False
            state.lease_owner, state.lease_until = self.owner, timestamp + config["run_seconds"] + 180
            state.last_started_at = state.updated_at = timestamp
            return True

    def release(self, config: dict[str, Any], result: dict[str, Any], halt: bool) -> None:
        with self.database.sessions.begin() as db:
            if self.database.is_sqlite:
                db.execute(text("BEGIN IMMEDIATE"))
            state = _state(db)
            if state.lease_owner != self.owner:
                return  # another process took over an expired lease
            timestamp = now()
            totals = dict(state.totals or {})
            totals["runs"] = int(totals.get("runs", 0)) + 1
            totals["compressed"] = int(totals.get("compressed", 0)) + int(result.get("compressed") or 0)
            totals["bytes_saved"] = int(totals.get("bytes_saved", 0)) + max(0, int(result.get("bytes_before") or 0) - int(result.get("bytes_after") or 0))
            state.totals = totals
            state.last_result = {**result, "finished_at": timestamp}
            state.lease_owner = state.lease_until = None
            state.last_finished_at = state.updated_at = timestamp
            state.next_run_at = timestamp + config["interval_seconds"]
            if halt:
                state.halted_at = timestamp
                state.halted_reason = (result.get("reason") or result.get("status") or "unknown failure")[:1000]
                logger.warning("Snapshot compression halted: %s", state.halted_reason)

    async def run_child(self, config: dict[str, Any]) -> dict[str, Any]:
        """Run one compaction in its own low-priority process, with a hard time limit."""
        from .proctoring import media_root
        log_folder = media_root() / ".compaction"
        log_folder.mkdir(parents=True, exist_ok=True)
        hard_limit = config["run_seconds"] + 60
        # Same working directory and environment as this server, so relative database
        # and snapshot paths resolve identically; the package is importable from it.
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT_ROOT), env.get("PYTHONPATH", "")]))
        options: dict[str, Any] = {"stdout": subprocess.PIPE, "stdin": subprocess.DEVNULL, "env": env}
        if os.name == "nt":
            options["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with open(log_folder / "last-run.log", "wb") as log:
            process = subprocess.Popen([*self.command, "--budget", str(config["run_seconds"])], stderr=log, **options)
            self.process = process
            deadline = time.monotonic() + hard_limit
            try:
                while process.poll() is None:
                    if time.monotonic() > deadline:
                        process.kill()
                        await asyncio.to_thread(process.wait, 10)
                        return {"status": "timeout", "reason": f"the compression process did not finish within {hard_limit} seconds and was stopped"}
                    await asyncio.sleep(1)
            except asyncio.CancelledError:
                # This server is stopping: the child stops too. Whatever it finished is
                # recorded; a file replaced but not yet recorded carries the marker.
                process.terminate()
                raise
            finally:
                self.process = None
            output = process.stdout.read().decode("utf-8", "replace") if process.stdout else ""
        lines = [line for line in output.splitlines() if line.strip().startswith("{")]
        try:
            result = json.loads(lines[-1]) if lines else None
        except ValueError:
            result = None
        if not isinstance(result, dict):
            return {"status": "error", "reason": f"the compression process ended (exit code {process.returncode}) without a result"}
        if process.returncode != 0 and result.get("status") in GOOD_ENDINGS:
            result = {**result, "status": "error", "reason": f"the compression process failed (exit code {process.returncode})"}
        return result


# ---------------------------------------------------------------- administrator API

def status_payload(db) -> dict[str, Any]:
    config = settings()
    state = db.get(MaintenanceTask, TASK)
    timestamp = now()
    pending = db.scalar(select(func.count()).select_from(ProctorMedia).where(
        ProctorMedia.compressed_at.is_(None), ProctorMedia.created_at <= timestamp - config["min_age_seconds"])) or 0
    compressed, saved = db.execute(select(func.count(), func.coalesce(func.sum(ProctorMedia.original_size - ProctorMedia.size), 0))
                                   .where(ProctorMedia.compressed_at.is_not(None), ProctorMedia.original_size > ProctorMedia.size)).one()
    running = bool(state and state.lease_owner and state.lease_until and state.lease_until > timestamp)
    if not config["enabled"]:
        status = "off"
    elif not pillow_available():
        status = "unsupported"
    elif state and state.halted_at:
        status = "halted"
    elif state and not state.enabled:
        status = "paused"
    elif running:
        status = "running"
    else:
        status = "waiting"
    last = (state.last_result if state else None) or {}
    return {"status": status, "interval_minutes": config["interval_seconds"] // 60, "server_time": timestamp,
            "halted_at": state.halted_at if state else None, "halted_reason": state.halted_reason if state else "",
            "next_run_at": state.next_run_at if state and state.enabled and not state.halted_at else None,
            "last_started_at": state.last_started_at if state else None, "last_finished_at": state.last_finished_at if state else None,
            "last_result": last, "deferred": last.get("status") == "busy", "pending": pending,
            "compressed": compressed or 0, "bytes_saved": int(saved or 0), "totals": (state.totals if state else None) or {}}


# Not under /admin/media/: GET /admin/media/{media_id} serves snapshot files.
@router.get("/admin/snapshot-compaction")
def compaction_status(request: Request, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        return status_payload(db)


@router.post("/admin/snapshot-compaction/{action}")
def compaction_action(request: Request, action: Literal["resume", "pause", "run"], actor=Depends(require_admin)):
    """Resume after a halt, pause the schedule, or ask for a run as soon as possible."""
    from .router import audit
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        state = _state(db)
        if action == "run" and state.halted_at:
            raise HTTPException(409, "Compression is halted. Read the reason, then resume it.")
        if action == "pause":
            state.enabled = False
        else:
            state.enabled = True
            state.next_run_at = now()
            if action == "resume":
                state.halted_at, state.halted_reason = None, ""
        state.updated_at = now()
        audit(db, actor, f"media.compaction_{action}", TASK)
    with database.sessions() as db:
        return status_payload(db)


if __name__ == "__main__":
    sys.exit(main())
