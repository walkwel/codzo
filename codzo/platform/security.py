"""Opaque server-side sessions, password hashing and origin validation."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from sqlalchemy import delete, select, text

from .database import Admin, Candidate, Database, LoginSession, Throttle, now

COOKIE = "walkwel_session"
ITERATIONS = 310_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), ITERATIONS).hex()
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
        return hmac.compare_digest(expected, actual)
    except (ValueError, TypeError):
        return False


def bootstrap(database: Database):
    username = os.getenv("CODZO_ADMIN_USERNAME", "admin").strip()
    password = os.getenv("CODZO_ADMIN_PASSWORD", "")
    if not password:
        return
    if len(password) < 12 or len(password) > 256:
        raise RuntimeError("CODZO_ADMIN_PASSWORD must contain 12 to 256 characters")
    with database.sessions.begin() as db:
        if db.scalar(select(Admin).where(Admin.username == username)) is None:
            from sqlalchemy.dialects.sqlite import insert as sqlite_insert
            from sqlalchemy.dialects.postgresql import insert as postgres_insert
            insert = sqlite_insert if database.is_sqlite else postgres_insert
            db.execute(insert(Admin).values(username=username, password_hash=hash_password(password)).on_conflict_do_nothing(index_elements=["username"]))


def allowed_origins(request: Request) -> list[str]:
    """CODZO_PUBLIC_ORIGIN may list several comma-separated origins, e.g. a local
    admin address plus the HTTPS tunnel candidates use; unset means this host."""
    configured = [o.strip().strip("'\"").rstrip("/") for o in os.getenv("CODZO_PUBLIC_ORIGIN", "").split(",")]
    return [o for o in configured if o] or [str(request.base_url).rstrip("/")]


def validate_origin(request: Request):
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    origin = request.headers.get("origin")
    allowed = allowed_origins(request)
    # Sec-Fetch-Site covers modern browsers even when Origin is omitted.
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-site requests are not permitted")
    if origin and origin.rstrip("/") not in allowed:
        raise HTTPException(403, "Request origin does not match this platform")
    referer = request.headers.get("referer")
    if not origin and referer:
        parsed = urlsplit(referer)
        if f"{parsed.scheme}://{parsed.netloc}" not in allowed:
            raise HTTPException(403, "Request origin does not match this platform")


def identity(request: Request, required: str | None = None) -> tuple[str, str] | None:
    token = request.cookies.get(COOKIE, "")
    if len(token) > 128:
        token = ""
    digest = hashlib.sha256(token.encode()).hexdigest()
    with request.app.state.platform.sessions() as db:
        session = db.get(LoginSession, digest) if token else None
        if session and session.expires_at > now() and (required is None or session.role == required):
            cls = Admin if session.role == "admin" else Candidate
            if db.get(cls, session.subject_id):
                return session.role, session.subject_id
    if required:
        raise HTTPException(401, "Sign in to continue")
    return None


def require_admin(request: Request) -> str:
    return identity(request, "admin")[1]


_SEB_KEYS: dict[str, tuple[float, str]] = {}


def public_origin(request: Request) -> str:
    """The configured origin this request arrived on (first configured otherwise)."""
    origins = allowed_origins(request)
    return next((o for o in origins if urlsplit(o).netloc == request.url.netloc), origins[0])


def safe_exam_browser_verified(request: Request, config_key: str) -> bool:
    """Safe Exam Browser Config Key check (https://safeexambrowser.org/developer/seb-config-key.html).

    SEB sends ``X-SafeExamBrowser-ConfigKeyHash = SHA256(absolute URL + Config Key)``
    on requests from its classic engine. The modern engine exposes the same value
    for the page URL through ``SafeExamBrowser.security.configKey``; the app sends
    it with the page URL so either form can be verified without the key leaving
    the server.
    """
    key = config_key.lower()
    origin = public_origin(request)
    header = request.headers.get("x-safeexambrowser-configkeyhash", "").lower()
    if header:
        url = origin + request.url.path + (("?" + request.url.query) if request.url.query else "")
        if hmac.compare_digest(hashlib.sha256((url + key).encode()).hexdigest(), header):
            return True
    page_hash = request.headers.get("x-walkwel-seb-config-key-hash", "").lower()
    page_url = request.headers.get("x-walkwel-seb-page-url", "").split("#", 1)[0]
    if page_hash and (page_url == origin or page_url.startswith(origin + "/")):
        return hmac.compare_digest(hashlib.sha256((page_url + key).encode()).hexdigest(), page_hash)
    return False


def require_safe_exam_browser(request: Request, config_key: str):
    if config_key and not safe_exam_browser_verified(request, config_key):
        raise HTTPException(403, "This assessment must be taken in Safe Exam Browser using the configuration provided by your placement team.")


def require_candidate(request: Request) -> str:
    candidate_id = identity(request, "candidate")[1]
    cached = _SEB_KEYS.get(candidate_id)
    if cached and cached[0] > now():
        key = cached[1]
    else:
        from .database import Assessment
        with request.app.state.platform.sessions() as db:
            candidate = db.get(Candidate, candidate_id)
            assessment = db.get(Assessment, candidate.assessment_id) if candidate else None
            key = ((assessment.proctoring or {}).get("seb_config_key") or "") if assessment else ""
        if len(_SEB_KEYS) > 5000:
            _SEB_KEYS.clear()
        _SEB_KEYS[candidate_id] = (now() + 30, key)
    require_safe_exam_browser(request, key)
    return candidate_id


def set_session(request: Request, response: Response, role: str, subject: str, credential_hash: str | None = None, exclusive: bool = False):
    token = secrets.token_urlsafe(40)
    hours = min(72, max(1, int(os.getenv("CODZO_SESSION_HOURS", "12"))))
    with request.app.state.platform.sessions.begin() as db:
        if role == "candidate" and credential_hash is not None:
            if request.app.state.platform.is_sqlite:
                db.execute(text("BEGIN IMMEDIATE"))
            candidate = db.scalar(select(Candidate).where(Candidate.id == subject).with_for_update())
            if not candidate or not hmac.compare_digest(candidate.pin_hash, credential_hash):
                raise HTTPException(409, "Your access PIN changed while signing in. Resume with the updated PIN.")
        if exclusive:
            # One device at a time: a second sign-in (a friend with the PIN, a second
            # laptop) ends every other session for this candidate.
            db.execute(delete(LoginSession).where(LoginSession.role == role, LoginSession.subject_id == subject))
        old = request.cookies.get(COOKIE)
        if old:
            previous = db.get(LoginSession, hashlib.sha256(old.encode()).hexdigest())
            if previous:
                db.delete(previous)
        db.add(LoginSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), role=role, subject_id=subject, expires_at=now() + hours * 3600))
        db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=os.getenv("CODZO_COOKIE_SECURE", "false").lower() in {"1", "true", "yes"}, max_age=hours * 3600, path="/")


def client_ip(request: Request) -> str:
    """The address a request came from. Behind a proxy this is the address uvicorn takes from
    X-Forwarded-For, trusting only the proxies listed in --forwarded-allow-ips (docker-compose.yml)."""
    return (request.client.host if request.client else "")[:64]


def throttle(request: Request, scope: str, limit: int = 30, seconds: int = 60):
    """Database-backed windows remain effective across API replicas."""
    host = request.client.host if request.client else "unknown"
    key = hashlib.sha256(f"{scope}:{host}".encode()).hexdigest()
    window = int(now() // seconds)
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        from sqlalchemy.dialects.postgresql import insert as postgres_insert
        insert = sqlite_insert if database.is_sqlite else postgres_insert
        db.execute(insert(Throttle).values(key=key, window=window, count=0).on_conflict_do_nothing(index_elements=["key"]))
        row = db.scalar(select(Throttle).where(Throttle.key == key).with_for_update())
        if row.window != window:
            row.window, row.count = window, 0
        if row.count >= limit:
            raise HTTPException(429, "Too many requests. Please try again shortly.", headers={"Retry-After": str(seconds)})
        row.count += 1
