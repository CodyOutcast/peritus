import re

import psycopg

from peritus.web.auth import COOKIE
from conftest import TEST_PASSWORD


def login(client, password=TEST_PASSWORD):
    response = client.get("/login")
    assert response.status_code == 200
    csrf = re.search(r'name="csrf" value="([^"]+)"', response.text).group(1)
    return client.post("/login", data={"username": "owner", "password": password, "csrf": csrf}, follow_redirects=False)


def test_private_routes_and_unconfigured_login(client, settings):
    assert client.get("/api/status").status_code == 401
    for page in ("/", "/research", "/performance", "/reports/private.dump"):
        assert client.get(page, follow_redirects=False).status_code == 303
    assert client.get("/healthz").json()["trading"] == "disabled"
    assert client.post("/login", data={"username": "owner", "password": TEST_PASSWORD}).status_code == 403


def test_login_csrf_session_and_logout(client):
    response = login(client)
    assert response.status_code == 303
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
    assert client.get("/").status_code == 200
    for page in ("/research", "/performance"):
        assert client.get(page).status_code == 200
    data = client.get("/api/status").json()
    assert data["control"]["execution_mode"] == "disabled"
    assert float(data["control"]["authorized_capital"]) == 0
    assert all(value is None for value in data["pnl"].values())
    assert client.post("/logout", data={"csrf": "invalid"}).status_code == 403
    page = client.get("/")
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    old_token = client.cookies.get(COOKIE)
    assert client.post("/logout", data={"csrf": csrf}, follow_redirects=False).status_code == 303
    client.cookies.set(COOKIE, old_token, domain="testserver.local", path="/")
    assert client.get("/api/status").status_code == 401


def test_expiry_and_password_revocation(client, database):
    assert login(client).status_code == 303
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE dashboard_session SET last_seen=now()-interval '31 minutes'")
    assert client.get("/api/status").status_code == 401
    assert login(client).status_code == 303
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE dashboard_session SET expires_at=now()-interval '1 second'")
    assert client.get("/api/status").status_code == 401
    assert login(client).status_code == 303
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE dashboard_session SET password_fingerprint='revoked'")
    assert client.get("/api/status").status_code == 401


def test_login_rate_limit_and_form_size(client):
    for _ in range(10):
        assert login(client, "incorrect").status_code == 401
    assert login(client, "incorrect").status_code == 429
    assert client.post("/login", content=b"x"*9000, headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 413
    assert client.post("/login", content=b"a=1&a=2", headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 400


def test_database_failure_preserves_auth_boundary(client):
    assert login(client).status_code == 303
    client.portal.call(client.app.state.pool.close)
    response = client.get("/api/status")
    assert response.status_code == 503
    assert "unavailable" in response.text
    assert TEST_PASSWORD not in response.text
