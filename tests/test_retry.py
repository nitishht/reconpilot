from reconpilot.clients.base import should_retry


def test_retries_when_waiting_can_help():
    for code in (429, 500, 502, 503, 504):
        assert should_retry(code) is True


def test_does_not_retry_other_codes():
    for code in (200, 400, 401, 403, 404):
        assert should_retry(code) is False
