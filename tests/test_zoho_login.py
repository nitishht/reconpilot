from pathlib import Path

import httpx
import pytest
from dotenv import dotenv_values

from scripts.zoho_login import login


def fake_zoho(orgs: list[dict[str, str]]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "accounts.zoho.in":
            reply = {"access_token": "acc-123", "refresh_token": "ref-SECRET", "expires_in": 3600}
            return httpx.Response(200, json=reply)
        assert request.url.path == "/books/v3/organizations"
        return httpx.Response(200, json={"organizations": orgs})

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def zoho_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZOHO_CLIENT_ID", "cid")
    monkeypatch.setenv("ZOHO_CLIENT_SECRET", "cs")


def test_saves_refresh_token_without_printing_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / ".env"
    env.write_text("OTHER=keep\n")
    login("grant", env, fake_zoho([{"organization_id": "600123", "name": "Torque & Thread"}]))
    values = dotenv_values(env)
    assert values["ZOHO_REFRESH_TOKEN"] == "ref-SECRET"
    assert values["ZOHO_ORG_ID"] == "600123"
    assert values["OTHER"] == "keep"
    printed = capsys.readouterr().out
    assert "ref-SECRET" not in printed
    assert "acc-123" not in printed


def test_two_orgs_are_listed_but_not_chosen(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    orgs = [{"organization_id": "1", "name": "A"}, {"organization_id": "2", "name": "B"}]
    login("grant", env, fake_zoho(orgs))
    assert "ZOHO_ORG_ID" not in dotenv_values(env)
