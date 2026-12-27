import httpx

from reconpilot.agent.pacing import CHARS_PER_TOKEN, LIMITS, Pacer

GEMMA = "gemma-4-31b-it"


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def request(tokens: int) -> httpx.Request:
    return httpx.Request("POST", "https://example.com", content=b"x" * tokens * CHARS_PER_TOKEN)


def test_waits_when_the_minute_has_too_many_requests() -> None:
    time = FakeTime()
    pacer = Pacer(GEMMA, sleep=time.sleep, clock=lambda: time.now)
    for _ in range(LIMITS[GEMMA][0]):
        pacer(request(1))
    assert time.now == 0
    pacer(request(1))
    assert time.now >= 60


def test_waits_when_the_minute_has_too_many_tokens() -> None:
    time = FakeTime()
    pacer = Pacer(GEMMA, sleep=time.sleep, clock=lambda: time.now)
    pacer(request(10_000))
    pacer(request(6_000))
    assert time.now == 0
    pacer(request(1))
    assert time.now >= 60


def test_waiting_time_is_counted() -> None:
    time = FakeTime()
    pacer = Pacer(GEMMA, sleep=time.sleep, clock=lambda: time.now)
    pacer(request(16_000))
    assert pacer.waited == 0
    pacer(request(1))
    assert pacer.waited == time.now >= 60


def test_one_huge_request_does_not_wait_forever() -> None:
    time = FakeTime()
    Pacer(GEMMA, sleep=time.sleep, clock=lambda: time.now)(request(50_000))
    assert time.now == 0


def test_each_model_has_its_own_limits() -> None:
    time = FakeTime()
    pacer = Pacer("gemini-3.5-flash-lite", sleep=time.sleep, clock=lambda: time.now)
    for _ in range(15):
        pacer(request(10_000))  # far over Gemma's token limit
    assert time.now == 0
    pacer(request(1))
    assert time.now >= 60
