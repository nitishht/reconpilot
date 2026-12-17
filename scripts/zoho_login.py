"""Get a Zoho refresh token once and save it to .env, without printing it.

Before you run this:
  1. In https://api-console.zoho.in make a Self Client.
  2. Put ZOHO_CLIENT_ID and ZOHO_CLIENT_SECRET in .env.
  3. In the Self Client "Generate Code" tab, enter the scopes and make a code.
     The code lasts only a few minutes and works once, so run this straight away.

Run:  python scripts/zoho_login.py
"""

import getpass
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv, set_key

from reconpilot.clients.auth import exchange_zoho_grant_code
from reconpilot.clients.base import TIMEOUT_SECONDS, ApiError
from reconpilot.clients.zoho import BASE_URL

ENV_PATH = Path(__file__).resolve().parents[1] / ".env"


def list_organizations(http: httpx.Client, access_token: str) -> list[dict[str, str]]:
    """Organization ids are not secret. Needs the ZohoBooks.settings.READ scope."""
    response = http.get(
        f"{BASE_URL}/organizations",
        headers={"Authorization": f"Zoho-oauthtoken {access_token}"},
    )
    if response.status_code != 200:
        return []
    return response.json().get("organizations", [])


def login(code: str, env_path: Path, http: httpx.Client) -> None:
    tokens = exchange_zoho_grant_code(
        code, os.environ["ZOHO_CLIENT_ID"], os.environ["ZOHO_CLIENT_SECRET"], http
    )
    env_path.touch(exist_ok=True)
    set_key(str(env_path), "ZOHO_REFRESH_TOKEN", tokens["refresh_token"])
    print(f"Saved ZOHO_REFRESH_TOKEN to {env_path.name}.")

    orgs = list_organizations(http, tokens["access_token"])
    if not orgs:
        print("Could not list organizations. Check the ZohoBooks.settings.READ scope.")
        return
    for org in orgs:
        print(f"Organization: {org.get('organization_id')}  {org.get('name')}")
    if len(orgs) == 1:
        set_key(str(env_path), "ZOHO_ORG_ID", str(orgs[0]["organization_id"]))
        print(f"Saved ZOHO_ORG_ID to {env_path.name}.")
    else:
        print("More than one organization: put the right one in ZOHO_ORG_ID yourself.")


def main() -> None:
    load_dotenv(ENV_PATH)
    for name in ("ZOHO_CLIENT_ID", "ZOHO_CLIENT_SECRET"):
        if not os.environ.get(name):
            raise SystemExit(f"{name} is not set in .env")
    code = getpass.getpass("Zoho grant code (hidden): ").strip()
    if not code:
        raise SystemExit("No code given.")
    try:
        login(code, ENV_PATH, httpx.Client(timeout=TIMEOUT_SECONDS))
    except ApiError as error:
        raise SystemExit(f"Failed: {error}. Make a new code and try again.") from None


if __name__ == "__main__":
    main()
