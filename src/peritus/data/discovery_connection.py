"""Bounded public connection diagnostics. Never retain messages, URLs or headers."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def failure(exc, backoff, jitter=0, *, now=None):
    response = getattr(exc, 'response', None)
    status = getattr(response, 'status_code', None)
    status = status if type(status) is int and 100 <= status <= 599 else None
    errno = getattr(exc, 'errno', None)
    errno = errno if type(errno) is int and 0 <= errno <= 65535 else None
    received = getattr(exc, 'rcvd', None)
    close = getattr(received, 'code', None)
    close = close if type(close) is int and 1000 <= close <= 4999 else None
    category = ('rate_limited' if status == 429 else 'access_rejected' if status in (401, 403)
                else 'provider_http_error' if status and status >= 500 else 'handshake_rejected' if status
                else 'connection_refused' if isinstance(exc, ConnectionRefusedError)
                else 'connection_timeout' if isinstance(exc, TimeoutError)
                else 'connection_closed' if close else 'connection_error')
    retry_after = None
    if status in (429, 503):
        try:
            value = response.headers.get('Retry-After', '')
            if isinstance(value, str) and len(value) <= 128:
                if value.isascii() and value.isdecimal():
                    retry_after = min(int(value), 86400)
                else:
                    when = parsedate_to_datetime(value)
                    if when.tzinfo:
                        retry_after = min(max(0, (when-(now or datetime.now(timezone.utc))).total_seconds()), 86400)
        except (AttributeError, TypeError, ValueError, OverflowError):
            pass
    delay = max(min(max(backoff, 1), 60), retry_after or 0) + min(max(jitter, 0), 1)
    return {'error_category': category, 'http_status': status, 'network_errno': errno,
            'websocket_close_code': close, 'provider_retry_after_seconds': retry_after,
            'retry_seconds': delay, 'failure_origin': 'unconfirmed'}
