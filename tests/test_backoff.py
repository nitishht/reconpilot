from reconpilot.clients.base import backoff_seconds


def test_wait_doubles_each_attempt():
    assert backoff_seconds(1) == 1
    assert backoff_seconds(2) == 2
    assert backoff_seconds(3) == 4


def test_wait_never_exceeds_30_seconds():
    assert backoff_seconds(10) == 30
