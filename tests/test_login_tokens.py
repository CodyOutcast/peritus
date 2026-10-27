"""Login rejection diagnostics must retain the authentication boundary."""
import time

import pytest

from peritus.settings import Settings
from peritus.web.auth import login_token, login_token_error, valid_login_token


@pytest.fixture
def token_settings():
    return Settings(dashboard_session_secret="fixture-sign-in-secret-at-least-32-characters")


def test_cookie_form_binding_and_safe_rejection_codes(token_settings):
    first, second = login_token(token_settings), login_token(token_settings)
    assert valid_login_token(token_settings, first, first)
    assert login_token_error(token_settings, first, first) is None
    for cookie, form, reason in (
        ("", first, "cookie_missing"),
        (first, "", "form_token_missing"),
        (second, first, "token_mismatch"),
        ("malformed", "malformed", "token_invalid"),
        ("x" * 257, "x" * 257, "token_invalid"),
    ):
        assert login_token_error(token_settings, cookie, form) == reason
        assert not valid_login_token(token_settings, cookie, form)


def test_signature_and_server_time_are_checked(token_settings, monkeypatch):
    issued = int(time.time())
    monkeypatch.setattr("peritus.web.auth.time.time", lambda: issued)
    token = login_token(token_settings)
    for age, reason in ((0, None), (599.9, None), (600, "token_expired"), (-1, "clock_mismatch")):
        monkeypatch.setattr("peritus.web.auth.time.time", lambda: issued + age)
        assert login_token_error(token_settings, token, token) == reason
        assert valid_login_token(token_settings, token, token) == (reason is None)
    forged = token.rsplit(".", 1)[0] + ".forged"
    assert login_token_error(token_settings, forged, forged) == "signature_invalid"
    other = token_settings.model_copy(update={"dashboard_session_secret": "another-fixture-secret-with-at-least-32-characters"})
    other = Settings.model_validate(other.model_dump())
    assert login_token_error(other, token, token) == "signature_invalid"
