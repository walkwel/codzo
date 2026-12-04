"""Background snapshot compression: safe, verified, interruptible and halting on errors."""
from __future__ import annotations

import asyncio
import io
import json
import random
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import inspect, select, text

from codzo.platform import media_compaction as mc
from codzo.platform.database import Database, MaintenanceTask, ProctorMedia, now
from test_platform import PREFIX, join, platform  # noqa: F401  (fixture)

FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"  # passes upload checks, cannot be decoded


def screen_jpeg(seed=1, quality=60) -> bytes:
    """A screen-capture-like image: panels, text-like strokes and gradients."""
    rng = random.Random(seed)
    image = Image.new("RGB", (1280, 720), (244, 245, 251))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 240, 720), fill=(17, 26, 82))
    for y in range(40, 700, 22):
        x = 270
        while x < 1240:
            width = rng.randint(12, 70)
            draw.rectangle((x, y, x + width, y + 9), fill=(rng.randint(20, 90), rng.randint(20, 90), rng.randint(60, 140)))
            x += width + rng.randint(5, 12)
    for i in range(0, 240, 3):
        draw.line((i, 0, i, 720), fill=(17 + i // 8, 26, 82 + i // 6))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()


def camera_jpeg(seed=1, quality=80) -> bytes:
    rng = random.Random(seed)
    image = Image.linear_gradient("L").resize((320, 240)).convert("RGB")
    draw = ImageDraw.Draw(image)
    for _ in range(60):
        x, y = rng.randint(0, 300), rng.randint(0, 220)
        draw.ellipse((x, y, x + rng.randint(5, 40), y + rng.randint(5, 40)), fill=(rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()


def config(**overrides):
    return {**mc.settings(), "min_age_seconds": 120, "max_cpu": 100, "max_memory": 100, **overrides}


def quiet(*_):
    return None


def unmark(jpeg: bytes) -> bytes:
    """The same image without the compression marker (as if never processed)."""
    return jpeg[:2] + jpeg[2 + 4 + len(mc.MARKER):]


@pytest.fixture
def media(platform, tmp_path, monkeypatch):
    """A joined candidate and a snapshot folder; ``add`` stores a snapshot row and file."""
    root = tmp_path / "media"
    root.mkdir()
    monkeypatch.setenv("CODZO_MEDIA_DIR", str(root))
    body = {"title": "Snapshots", "duration_minutes": 30, "sets": [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}]}]}
    created = platform.admin.post(PREFIX + "/admin/assessments", json=body).json()
    published = platform.admin.post(PREFIX + f"/admin/assessments/{created['id']}/publish").json()
    _, attempt, _ = join(platform, published)

    def add(data: bytes, kind="screen", age=600, write=True):
        with platform.db.sessions.begin() as db:
            row = ProctorMedia(candidate_id=attempt["id"], assessment_id=published["id"], kind=kind, path="", size=len(data),
                               created_at=now() - age)
            db.add(row)
            db.flush()
            relative = Path(published["id"]) / attempt["id"] / f"{row.id}-{kind}.jpg"
            row.path = str(relative)
            if write:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_bytes(data)
            return row.id

    return SimpleNamespace(root=root, add=add, assessment=published, candidate=attempt["id"], db=platform.db)


def row(media, media_id) -> ProctorMedia:
    with media.db.sessions() as db:
        return db.get(ProctorMedia, media_id)


def file_bytes(media, media_id) -> bytes:
    return (media.root / row(media, media_id).path).read_bytes()


def run(media, **kwargs):
    kwargs.setdefault("load_check", quiet)
    return mc.run_compaction(media.db, media.root, config(), budget_seconds=60, pause=lambda _: None, **kwargs)


def test_recompress_scales_screens_keeps_cameras_and_marks_both():
    screen = mc.recompress(screen_jpeg(), "screen", config())
    assert mc.is_marked(screen) and mc.verify(screen) == (1024, 576) and len(screen) < len(screen_jpeg())
    camera = mc.recompress(camera_jpeg(), "camera", config())
    assert mc.is_marked(camera) and mc.verify(camera) == (320, 240)
    assert camera.startswith(b"\xff\xd8\xff") and camera.endswith(b"\xff\xd9")  # still passes the upload checks
    with pytest.raises((ValueError, OSError)):
        mc.recompress(FAKE_JPEG, "camera", config())
    mc.self_test(config())


def test_a_run_compresses_old_snapshots_and_leaves_everything_else_untouched(platform, media):
    old = [media.add(screen_jpeg(seed=i), "screen") for i in range(3)] + [media.add(camera_jpeg(seed=i), "camera") for i in range(3)]
    before = {media_id: file_bytes(media, media_id) for media_id in old}
    recent = media.add(screen_jpeg(seed=9), "screen", age=5)
    fake = media.add(FAKE_JPEG, "camera")
    missing = media.add(screen_jpeg(seed=4), "screen", write=False)
    tiny = media.add(unmark(mc.recompress(camera_jpeg(seed=7), "camera", config())), "camera")  # already small
    tiny_before = file_bytes(media, tiny)
    usage_before = platform.admin.get(PREFIX + f"/admin/assessments/{media.assessment['id']}/media").json()["total"]["bytes"]
    result = run(media)
    assert result["status"] == "complete" and result["compressed"] == 6 and result["unreadable"] == 1
    assert result["bytes_after"] < result["bytes_before"]
    for media_id in old:
        stored, data = row(media, media_id), file_bytes(media, media_id)
        assert mc.is_marked(data) and stored.size == len(data) < stored.original_size == len(before[media_id])
        assert stored.compressed_at is not None
        # The live monitor serves the compressed file, and it is a valid JPEG.
        served = platform.admin.get(PREFIX + f"/admin/media/{media_id}")
        assert served.status_code == 200 and served.content == data and mc.verify(served.content)
    assert Image.open(io.BytesIO(file_bytes(media, old[0]))).width == 1024
    assert row(media, recent).compressed_at is None and not mc.is_marked(file_bytes(media, recent))
    assert file_bytes(media, fake) == FAKE_JPEG and row(media, fake).compressed_at is not None  # never touched, never retried
    assert row(media, missing).compressed_at is not None
    assert file_bytes(media, tiny) == tiny_before and row(media, tiny).original_size == row(media, tiny).size
    usage_after = platform.admin.get(PREFIX + f"/admin/assessments/{media.assessment['id']}/media").json()["total"]["bytes"]
    assert usage_after < usage_before
    assert not list(mc.staging_folder(media.root).glob("*"))
    again = run(media)
    assert again["status"] == "complete" and again["processed"] == 0


def test_the_marker_makes_an_interrupted_run_safe(media):
    """A run stopped after replacing a file but before recording it never re-encodes it."""
    media_id = media.add(screen_jpeg(seed=3), "screen")
    replaced = mc.recompress(screen_jpeg(seed=3), "screen", config())
    (media.root / row(media, media_id).path).write_bytes(replaced)
    result = run(media)
    assert result["skipped"] == 1 and result["compressed"] == 0
    assert file_bytes(media, media_id) == replaced and row(media, media_id).size == len(replaced)


def test_a_clean_up_during_a_run_wins_and_leaves_no_file(media, monkeypatch):
    doomed = media.add(screen_jpeg(seed=5), "screen")
    kept = media.add(screen_jpeg(seed=6), "screen", age=500)
    prepare = mc._prepare

    def prepare_then_purge(root, snapshot, settings):
        item = prepare(root, snapshot, settings)
        if snapshot.id == doomed:  # an administrator deletes this snapshot right now
            path = media.root / snapshot.path
            with media.db.sessions.begin() as db:
                db.execute(text("DELETE FROM platform_proctor_media WHERE id = :id"), {"id": doomed})
            path.unlink()
        return item

    monkeypatch.setattr(mc, "_prepare", prepare_then_purge)
    result = run(media)
    assert result["removed"] == 1 and result["compressed"] == 1
    assert not list((media.root / media.assessment["id"] / media.candidate).glob(f"{doomed}*"))  # no orphan re-created
    assert mc.is_marked(file_bytes(media, kept))
    assert not list(mc.staging_folder(media.root).glob("*"))


def test_a_busy_server_ends_the_run_before_touching_anything(media):
    media_id = media.add(screen_jpeg(seed=2), "screen")
    original = file_bytes(media, media_id)
    result = run(media, load_check=lambda *_: "the server's CPU is 97% busy")
    assert result["status"] == "busy" and "97%" in result["reason"] and result["processed"] == 0
    assert file_bytes(media, media_id) == original and row(media, media_id).compressed_at is None


def test_a_file_in_use_is_left_for_the_next_run(media, monkeypatch):
    media_id = media.add(screen_jpeg(seed=8), "screen")
    original = file_bytes(media, media_id)
    replace = mc.os.replace
    calls = []

    def locked(source, target):
        calls.append(target)
        if len(calls) == 1:
            raise PermissionError("The process cannot access the file because it is being used by another process")
        return replace(source, target)

    monkeypatch.setattr(mc.os, "replace", locked)
    first = run(media)
    assert first["in_use"] == 1 and first["compressed"] == 0
    assert file_bytes(media, media_id) == original and row(media, media_id).compressed_at is None
    second = run(media)
    assert second["compressed"] == 1 and mc.is_marked(file_bytes(media, media_id))


def test_many_undecodable_snapshots_in_a_row_stop_the_run_as_an_error(media):
    for _ in range(12):
        media.add(FAKE_JPEG, "camera")
    with pytest.raises(mc.CompactionError, match="could be decoded"):
        mc.run_compaction(media.db, media.root, config(batch=12), budget_seconds=60, load_check=quiet, pause=lambda _: None)


def compactor_with(platform, result_or_error):
    compactor = mc.MediaCompactor(platform.app)

    async def fake_child(_config):
        if isinstance(result_or_error, Exception):
            raise result_or_error
        return dict(result_or_error)

    compactor.run_child = fake_child
    return compactor


def status(platform):
    response = platform.admin.get(PREFIX + "/admin/snapshot-compaction")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("failure", [
    {"status": "error", "reason": "OSError: [Errno 28] No space left on device"},
    {"status": "timeout", "reason": "the compression process did not finish within 660 seconds and was stopped"},
    {"status": "unsupported", "reason": "the image library (Pillow) is not installed on this server"},
    RuntimeError("the child process could not be started"),
])
def test_any_failure_halts_compression_until_an_administrator_resumes_it(platform, monkeypatch, failure):
    monkeypatch.setattr(mc, "busy_reason", quiet)
    assert status(platform)["status"] == "waiting"
    result = asyncio.run(compactor_with(platform, failure).tick())
    assert result["status"] in {"error", "timeout", "unsupported"}
    halted = status(platform)
    assert halted["status"] == "halted" and halted["halted_reason"] and halted["next_run_at"] is None
    # Halted means stopped for good: later checks never start a run.
    assert asyncio.run(compactor_with(platform, {"status": "complete"}).tick()) is None
    assert platform.admin.post(PREFIX + "/admin/snapshot-compaction/run").status_code == 409
    resumed = platform.admin.post(PREFIX + "/admin/snapshot-compaction/resume").json()
    assert resumed["status"] == "waiting" and not resumed["halted_reason"]
    assert asyncio.run(compactor_with(platform, {"status": "complete", "compressed": 3, "bytes_before": 900, "bytes_after": 500}).tick())["status"] == "complete"
    done = status(platform)
    assert done["last_result"]["status"] == "complete" and done["totals"]["compressed"] == 3 and done["totals"]["bytes_saved"] == 400
    actions = [entry["action"] for entry in platform.admin.get(PREFIX + "/admin/audit").json()]
    assert "media.compaction_resume" in actions


def test_a_busy_server_defers_the_run_and_the_schedule_continues(platform, monkeypatch):
    monkeypatch.setattr(mc, "busy_reason", lambda *_: "the server's CPU is 91% busy")
    compactor = compactor_with(platform, {"status": "complete"})
    result = asyncio.run(compactor.tick())
    assert result == {"status": "busy", "reason": "the server's CPU is 91% busy"}
    deferred = status(platform)
    assert deferred["status"] == "waiting" and deferred["deferred"] and deferred["next_run_at"] > deferred["server_time"]
    # Optional strict mode: load halts it like an error.
    monkeypatch.setenv("CODZO_MEDIA_COMPACTION_HALT_ON_LOAD", "1")
    platform.admin.post(PREFIX + "/admin/snapshot-compaction/run")
    asyncio.run(compactor.tick())
    assert status(platform)["status"] == "halted"


def test_runs_are_exclusive_across_processes_and_can_be_paused(platform, monkeypatch):
    monkeypatch.setattr(mc, "busy_reason", quiet)
    first, second = mc.MediaCompactor(platform.app), mc.MediaCompactor(platform.app)
    settings = mc.settings()
    assert first.claim(settings) is True
    assert second.claim(settings) is False  # the lease is held
    assert status(platform)["status"] == "running"
    first.release(settings, {"status": "complete"}, False)
    assert second.claim(settings) is False  # not due until the next interval
    platform.admin.post(PREFIX + "/admin/snapshot-compaction/run")
    assert second.claim(settings) is True
    second.release(settings, {"status": "complete"}, False)
    assert platform.admin.post(PREFIX + "/admin/snapshot-compaction/pause").json()["status"] == "paused"
    platform.admin.post(PREFIX + "/admin/snapshot-compaction/run")  # "run now" also re-enables
    assert status(platform)["status"] == "waiting"
    anonymous = TestClient(platform.app)
    assert anonymous.get(PREFIX + "/admin/snapshot-compaction").status_code == 401
    assert anonymous.post(PREFIX + "/admin/snapshot-compaction/resume").status_code == 401


def test_the_child_process_compresses_snapshots_end_to_end(platform, media, monkeypatch):
    monkeypatch.setenv("CODZO_MEDIA_COMPACTION_MAX_CPU", "100")
    monkeypatch.setenv("CODZO_MEDIA_COMPACTION_MAX_MEMORY", "100")
    ids = [media.add(screen_jpeg(seed=i), "screen") for i in range(4)] + [media.add(camera_jpeg(seed=i), "camera") for i in range(2)]
    compactor = mc.MediaCompactor(platform.app)
    result = asyncio.run(compactor.run_child({**mc.settings(), "run_seconds": 120}))
    assert result["status"] == "complete", result
    assert result["compressed"] == 6 and result["seconds"] >= 0
    assert all(mc.is_marked(file_bytes(media, media_id)) for media_id in ids)
    assert (media.root / ".compaction" / "last-run.log").exists()
    # And the whole scheduled path: claim, run in the child, record.
    platform.admin.post(PREFIX + "/admin/snapshot-compaction/run")
    monkeypatch.setattr(mc, "busy_reason", quiet)
    assert asyncio.run(compactor.tick())["status"] == "complete"
    assert status(platform)["last_result"]["status"] == "complete"


def test_the_child_reports_an_unsupported_server(monkeypatch, capsys):
    monkeypatch.setattr(mc, "pillow_available", lambda: False)
    assert mc.main(["--budget", "5"]) == 1
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["status"] == "unsupported" and "Pillow" in result["reason"]


def test_existing_databases_gain_the_compression_columns(tmp_path):
    url = f"sqlite:///{(tmp_path / 'older.db').as_posix()}"
    database = Database(url)
    with database.engine.begin() as connection:  # the snapshot table as earlier releases created it
        connection.execute(text("CREATE TABLE platform_proctor_media (id VARCHAR(32) PRIMARY KEY, candidate_id VARCHAR(32), "
                                "assessment_id VARCHAR(32), kind VARCHAR(12), round VARCHAR(16), path VARCHAR(300), size INTEGER, "
                                "created_at FLOAT)"))
        connection.execute(text("INSERT INTO platform_proctor_media VALUES ('m1', 'c1', 'a1', 'camera', NULL, 'a1/c1/x.jpg', 10, 1.0)"))
    database.initialize()
    with database.engine.connect() as connection:
        columns = {c["name"] for c in inspect(connection).get_columns("platform_proctor_media")}
        indexes = {i["name"] for i in inspect(connection).get_indexes("platform_proctor_media")}
        kept = connection.execute(text("SELECT size, compressed_at FROM platform_proctor_media")).one()
    assert {"compressed_at", "original_size"} <= columns and "ix_platform_proctor_media_compressed" in indexes
    assert tuple(kept) == (10, None)
    database.initialize()  # idempotent
    database.close()
