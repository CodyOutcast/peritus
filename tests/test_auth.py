import re

import psycopg

from peritus.web.auth import COOKIE, LOGIN_COOKIE, login_token, valid_login_token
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


def test_login_rejection_diagnostics_do_not_expose_secrets(client, caplog):
    response = client.get("/login")
    token = re.search(r'name="csrf" value="([^"]+)"', response.text).group(1)
    client.cookies.clear()
    rejected = client.post("/login", data={"username": "owner", "password": TEST_PASSWORD, "csrf": token})
    assert rejected.status_code == 403
    assert "cookie_missing" in rejected.text
    assert 'href="/login"' in rejected.text
    assert "cookie_missing" in caplog.text
    for secret in (token, TEST_PASSWORD):
        assert secret not in rejected.text
        assert secret not in caplog.text


def test_opening_another_login_page_preserves_first_form(client):
    first = client.get("/login")
    token = re.search(r'name="csrf" value="([^"]+)"', first.text).group(1)
    for url in ("/login", "/login?another-tab=1"):
        another = client.get(url)
        assert re.search(r'name="csrf" value="([^"]+)"', another.text).group(1) == token
        # Reopening a page must not extend the cookie's original ten-minute life.
        assert "set-cookie" not in another.headers
    response = client.post("/login", data={"username": "owner", "password": TEST_PASSWORD, "csrf": token}, follow_redirects=False)
    assert response.status_code == 303


def test_expired_or_malformed_login_cookie_is_replaced(client, monkeypatch):
    import time
    settings = client.app.state.settings
    now = time.time()
    with monkeypatch.context() as clock:
        clock.setattr("peritus.web.auth.time.time", lambda: now - 601)
        expired = login_token(settings)
    for invalid in (expired, "malformed"):
        client.cookies.clear()
        client.cookies.set(LOGIN_COOKIE, invalid, domain="testserver.local", path="/login")
        response = client.get("/login")
        fresh = re.search(r'name="csrf" value="([^"]+)"', response.text).group(1)
        assert fresh != invalid
        assert valid_login_token(settings, fresh, fresh)
        assert client.cookies.get(LOGIN_COOKIE) == fresh
        assert "Max-Age=600" in response.headers["set-cookie"]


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


def test_compressed_status_preserves_auth_and_uncached_current_state(client):
    assert client.get('/api/status',headers={'Accept-Encoding':'gzip'}).status_code==401
    assert login(client).status_code==303
    compressed=client.get('/api/status',headers={'Accept-Encoding':'gzip'})
    plain=client.get('/api/status',headers={'Accept-Encoding':'identity'})
    assert compressed.status_code==plain.status_code==200
    assert compressed.headers['Content-Encoding']=='gzip'
    assert 'Accept-Encoding' in compressed.headers['Vary']
    assert compressed.headers['Cache-Control']==plain.headers['Cache-Control']=='no-store'
    assert int(compressed.headers['Content-Length'])<len(compressed.content)/2
    assert compressed.json()['control']==plain.json()['control']
    assert compressed.json()['counts']==plain.json()['counts']
