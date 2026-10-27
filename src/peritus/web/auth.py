import hashlib
import hmac
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from peritus.settings import Settings

COOKIE = "peritus_session"
LOGIN_COOKIE = "peritus_login_csrf"
PASSWORDS = PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1)


def digest(settings: Settings, value: str) -> str:
    return hmac.new(settings.dashboard_session_secret.get_secret_value().encode(),
                    value.encode(), hashlib.sha256).hexdigest()


def fingerprint(settings: Settings) -> str:
    return hashlib.sha256(settings.dashboard_password_hash.get_secret_value().encode()).hexdigest()


def login_token(settings: Settings) -> str:
    value = f"{int(time.time())}.{secrets.token_urlsafe(24)}"
    return f"{value}.{digest(settings, 'login:' + value)}"


def login_token_error(settings: Settings, cookie: str, submitted: str) -> str | None:
    """Classify rejection without retaining any cookie or form contents."""
    if not cookie:
        return "cookie_missing"
    if not submitted:
        return "form_token_missing"
    if len(cookie) > 256 or len(submitted) > 256:
        return "token_invalid"
    if not hmac.compare_digest(cookie.encode(), submitted.encode()):
        return "token_mismatch"
    try:
        timestamp, nonce, signature = submitted.split(".")
        age = time.time() - int(timestamp)
        if not hmac.compare_digest(signature.encode(), digest(settings, f"login:{timestamp}.{nonce}").encode()):
            return "signature_invalid"
        if age < 0:
            return "clock_mismatch"
        if age >= 600:
            return "token_expired"
    except (ValueError, TypeError):
        return "token_invalid"
    return None


def valid_login_token(settings: Settings, cookie: str, submitted: str) -> bool:
    return login_token_error(settings, cookie, submitted) is None


def valid_password(settings: Settings, username: str, password: str) -> bool:
    try:
        correct_password = PASSWORDS.verify(settings.dashboard_password_hash.get_secret_value(), password)
        return correct_password and hmac.compare_digest(username.encode(), settings.dashboard_username.encode())
    except (VerificationError, InvalidHashError):
        return False


async def resolve_session(request) -> dict | None:
    settings = request.app.state.settings
    token = request.cookies.get(COOKIE, "")
    if not settings.login_ready or not token or len(token) > 128:
        return None
    idle = settings.policy["dashboard"]["idle_seconds"]
    async with request.app.state.pool.connection() as conn:
        result = await conn.execute("""UPDATE dashboard_session SET last_seen=now()
            WHERE token_hash=%s AND password_fingerprint=%s
            AND expires_at>now() AND last_seen>now()-(%s * interval '1 second')
            RETURNING token_hash""", (digest(settings, token), fingerprint(settings), idle))
        row = await result.fetchone()
    return row


async def allow_login(pool, settings: Settings, client: str) -> bool:
    client_hash = digest(settings, "client:" + client)
    limit = settings.policy["dashboard"]["login_attempts_per_15_minutes"]
    async with pool.connection() as conn:
        # One owner login; serialize admission to close concurrent rate-limit races.
        await conn.execute("SELECT pg_advisory_xact_lock(71933502)")
        await conn.execute("DELETE FROM login_attempt WHERE attempted_at < now()-interval '15 minutes'")
        row = await (await conn.execute("""SELECT count(*) AS total,
            count(*) FILTER(WHERE client_hash=%s) AS client_total FROM login_attempt""",
            (client_hash,))).fetchone()
        if row["client_total"] >= limit or row["total"] >= 100:
            return False
        await conn.execute("INSERT INTO login_attempt(client_hash) VALUES(%s)", (client_hash,))
    return True
