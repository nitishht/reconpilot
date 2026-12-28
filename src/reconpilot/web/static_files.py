"""Makes browsers load new CSS and JS after a deploy, instead of the old files they kept."""

import hashlib
import re
from pathlib import Path

from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

STATIC_DIR = Path(__file__).parent / "static"
CSS_OR_JS = re.compile(r'"/static/([^"?]+\.(?:css|js))"')


def file_hash(name: str) -> str:
    return hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:8]


def add_versions(page: str) -> str:
    """Add ?v=<hash> to CSS and JS links. Fonts stay as they are, to match the links in the CSS."""
    return CSS_OR_JS.sub(lambda link: f'"/static/{link[1]}?v={file_hash(link[1])}"', page)


class CheckedStaticFiles(StaticFiles):
    """no-cache lets a browser keep a file, but it must ask if there is a newer one."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response
