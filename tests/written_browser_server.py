"""Disposable browser-test server; never import from the production application.

Uses the real platform, database, worker and WrittenGrader request/validation path.
Only the external OpenAI HTTP transport is replaced, with explicit fixed fixtures.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = Path(os.environ.get("WALKWEL_QA_DIRECTORY", ROOT / "data" / "written-qa"))
PORT = int(os.environ.get("WALKWEL_QA_PORT", "8092"))
ARTIFACTS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
os.environ["CODZO_DATABASE_URL"] = "sqlite:///" + str(ARTIFACTS / "browser-platform.db").replace("\\", "/")
os.environ["CODZO_ADMIN_USERNAME"] = "written-qa-admin"
os.environ["CODZO_ADMIN_PASSWORD"] = "written-browser-test-only-2026"
os.environ["CODZO_OPENAI_API_KEY"] = "isolated-http-transport-test-key-not-real"
os.environ["CODZO_WRITTEN_MODEL"] = "qa-http-transport-fixture"
os.environ["CODZO_PUBLIC_ORIGIN"] = f"http://127.0.0.1:{PORT}"
os.environ["CODZO_WORKER_ENABLED"] = "false"
os.environ["CODZO_COOKIE_SECURE"] = "false"
# Proctoring snapshots from the rounds spec stay inside the disposable artifacts.
os.environ["CODZO_MEDIA_DIR"] = str(ARTIFACTS / "media")
# The written browser spec counts provider calls exactly, so it runs with the
# grade-after-finish policy; grading during the test is covered by pytest.
os.environ["CODZO_WRITTEN_GRADE_DELAY_SECONDS"] = "off"
# Email settings are entered on the Email settings page, as on a real server; the browser
# tests point them at this local SMTP server (see /__qa__/smtp), which keeps what it
# receives. Nothing leaves this machine.
os.environ.setdefault("CODZO_SECRET_KEY", "qa-only-secret-key-not-for-production")
sys.path.insert(0, str(ROOT / "tests"))
from smtp_sink import FakeSmtpServer  # noqa: E402

SMTP = FakeSmtpServer(username="qa-mailer", password="qa-smtp-password")

import httpx
from codzo.api import app
from codzo.platform.written_grading import RUBRIC_CRITERIA, WrittenGrader

calls = []


def openai_transport(request):
    """Protocol fixture, not an algorithm evaluator or a production fallback."""
    assert str(request.url) == "https://api.openai.com/v1/responses"
    payload = json.loads(request.content)
    context = json.loads(payload["input"][0]["content"][0]["text"])
    assert payload["store"] is False
    assert payload["text"]["format"]["strict"] is True
    assert {"problem", "task_expectations", "candidate_answer"} <= set(context)
    assert {"title", "statement", "function", "examples"} <= set(context["problem"])
    assert not {"candidate", "candidate_id", "name", "roll_number", "pin", "hidden_tests", "reference", "solutions"} & set(context)
    assert not {"hidden_tests", "hidden", "reference", "solutions", "candidate"} & set(context["problem"])
    answer = context["candidate_answer"]
    low = "QA_LOW_CASE" in answer
    points = [8, 5, 0, 0, 1, 1] if low else [32, 15, 12, 8, 8, 4]
    evidence = next(line for line in answer.splitlines() if line.strip())[:300]
    grade = {
        "criteria": [{"id": criterion["id"], "points": mark,
                      "evidence": evidence if mark else "",
                      "feedback": "Isolated HTTP fixture: verify review against the quoted answer."}
                     for criterion, mark in zip(RUBRIC_CRITERIA, points)],
        "algorithm_present": True, "fundamental_error": False,
        "time_complexity_stated": not low, "time_complexity_supported": not low,
        "space_complexity_stated": not low, "space_complexity_supported": not low,
        "meets_time_expectation": None if low else True,
        "meets_space_expectation": None if low else True,
        "instruction_manipulation_detected": False, "confidence": "high",
        "summary": "Isolated OpenAI HTTP fixture. Human review is required; this does not validate model grading quality.",
        "limitations": ["The external provider is mocked for deterministic browser verification."],
    }
    calls.append({"model": payload["model"], "context": context, "store": payload["store"],
                  "strict": payload["text"]["format"]["strict"]})
    return httpx.Response(200, headers={"x-request-id": f"qa-{len(calls)}"}, json={
        "id": f"resp_qa_{len(calls)}", "status": "completed", "output": [{
            "type": "message", "content": [{"type": "output_text", "text": json.dumps(grade)}]}]})


original_lifespan = app.router.lifespan_context


@asynccontextmanager
async def test_lifespan(instance):
    async with httpx.AsyncClient(transport=httpx.MockTransport(openai_transport)) as client:
        async with original_lifespan(instance):
            instance.state.written_grader = WrittenGrader(client)
            instance.state.workers.start()
            yield


app.router.lifespan_context = test_lifespan


@app.get("/__qa__/provider-calls")
def provider_calls():
    return {"count": len(calls), "requests": calls}


@app.get("/__qa__/smtp")
def smtp_server():
    """Where the local SMTP server listens and how to sign in (QA only)."""
    return {"host": SMTP.host, "port": SMTP.port, "username": SMTP.username, "password": SMTP.password}


@app.get("/__qa__/sent-mail")
def sent_mail(to: str = ""):
    """The emails the local SMTP server received (oldest first), optionally for one recipient."""
    found = []
    for message in SMTP.received():
        if to and to.lower() not in [r.lower() for r in message.recipients]:
            continue
        found.append({"from": str(message["From"]), "to": str(message["To"]), "subject": str(message["Subject"]),
                      "text": message.get_body(("plain",)).get_content(), "html": message.get_body(("html",)).get_content()})
    return {"count": len(found), "messages": found}


if __name__ == "__main__":
    import uvicorn
    # Match production keep-alive; the 5 s default races clients that reuse idle connections.
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning", timeout_keep_alive=60)
