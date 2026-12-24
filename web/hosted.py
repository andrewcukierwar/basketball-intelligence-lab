"""The site as one password-protected server, for Render (#874). Locally, use ``api:app`` instead.

``BILL_PASSWORD`` is required: without it the server does not start. Any user name works.
"""

import base64
import binascii
import os
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from pathlib import Path

from api import app
from fastapi import Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from loader import NoData, page

PASSWORD = os.environ.get("BILL_PASSWORD", "")
if len(PASSWORD) < 12:
    raise RuntimeError("Set BILL_PASSWORD to at least 12 characters")
PAGES = Path(__file__).parent / "dist"
if not (PAGES / "index.html").exists():
    raise RuntimeError("Build the pages first: npm run build")
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex, nofollow",
}


def allowed(header: str) -> bool:
    """Whether an ``Authorization`` header holds the password."""
    kind, _, value = header.partition(" ")
    if kind.lower() != "basic":
        return False
    try:
        given = base64.b64decode(value, validate=True).partition(b":")[2]
    except (binascii.Error, ValueError):
        return False
    return secrets.compare_digest(given, PASSWORD.encode())


@app.middleware("http")
async def guard(request: Request, call: Callable[[Request], Awaitable[Response]]) -> Response:
    path = request.scope["path"]  # what the router matches; ``request.url`` drops tabs and newlines
    if path != "/healthz" and not allowed(request.headers.get("Authorization", "")):
        answer = Response("Password needed", 401, {"WWW-Authenticate": 'Basic realm="BILL"'})
    else:
        answer = await call(request)
    answer.headers.update(HEADERS)
    fixed = path.startswith("/assets/") and answer.status_code == 200
    answer.headers["Cache-Control"] = "private, max-age=31536000" if fixed else "private, no-cache"
    return answer


app.add_middleware(GZipMiddleware, minimum_size=2000)


@app.get("/healthz", include_in_schema=False)
def health(response: Response) -> dict[str, object]:
    """Open to Render: whether there is data, and how many days old it is. Nothing else."""
    try:
        about = page("edition")
        assert isinstance(about, dict)
        age = (datetime.now(UTC).date() - date.fromisoformat(about["day"])).days
    except NoData:
        response.status_code = 503
        return {"ok": False}
    return {"ok": True, "days_old": age, "stale": age > 2}


@app.get("/{path:path}", include_in_schema=False)
def pages(path: str) -> Response:
    """A built file, or the page itself, which reads its own address."""
    if path.startswith("api/"):
        return Response("No such address", 404)
    wanted = (PAGES / path).resolve()
    inside = wanted.is_relative_to(PAGES.resolve()) and wanted.is_file()
    return FileResponse(wanted if inside else PAGES / "index.html")
