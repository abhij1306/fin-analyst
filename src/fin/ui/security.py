"""Local-only protections of the UI server (docs/product.md).

- It listens on 127.0.0.1 only (`fin.ui.server.serve`).
- A request whose Host header is not localhost or 127.0.0.1 on the server's port is refused, so a
  web page cannot reach the server through a DNS name it controls (DNS rebinding).
- A random token is made at start and put in the URL that is opened. The first request with
  `?token=` sets it as an HttpOnly, SameSite=Strict cookie and redirects without it. Every other
  request needs that cookie. There is no CORS, so another site cannot read answers.
"""

import secrets
from collections.abc import Awaitable, Callable
from urllib.parse import urlencode

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from fin.audit.errors import UiRequestRefused
from fin.output import escape

COOKIE = "fin_ui_token"
TOKEN_PARAM = "token"  # noqa: S105


def new_token() -> str:
    return secrets.token_urlsafe(32)


def allowed_hosts(port: int) -> set[str]:
    return {f"127.0.0.1:{port}", f"localhost:{port}"}


HOW_TO_OPEN = (
    "This page needs the link the terminal showed when the UI started: it carries the key that "
    "lets this browser in. Open that link again. If that terminal is closed, start the UI again "
    "and open the link it shows"
)


def refusal(message: str, status: int) -> HTMLResponse:
    """A page that says what was refused and what to do; an htmx request reloads the whole page so
    the browser shows it instead of swapping nothing."""
    error = UiRequestRefused(message)
    page = (
        '<!doctype html><html lang="en-IN"><head><meta charset="utf-8"><title>fin</title></head>'
        f"<body><main><h1>The UI cannot open this page</h1><p>{escape.html(error.message)}</p>"
        f"<p>{error.code}</p></main></body></html>"
    )
    return HTMLResponse(page, status_code=status, headers={"HX-Refresh": "true"})


def protect(
    token: str, port: int
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """The middleware function: Host check, token hand-off, cookie check."""
    hosts = allowed_hosts(port)

    async def middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.headers.get("host", "").lower() not in hosts:
            return refusal("this server answers only on 127.0.0.1 and localhost", 400)
        offered = request.query_params.get(TOKEN_PARAM)
        if offered is not None:
            if not secrets.compare_digest(offered.encode(), token.encode()):
                return refusal(f"The key in this link is wrong. {HOW_TO_OPEN}", 401)
            rest = [(k, v) for k, v in request.query_params.multi_items() if k != TOKEN_PARAM]
            target = request.url.path + (f"?{urlencode(rest)}" if rest else "")
            response = RedirectResponse(target, status_code=303)
            response.set_cookie(  # NOSONAR
                COOKIE, token, httponly=True, samesite="strict", path="/"
            )
            return response
        if not secrets.compare_digest(request.cookies.get(COOKIE, "").encode(), token.encode()):
            return refusal(HOW_TO_OPEN, 401)
        return await call_next(request)

    return middleware
