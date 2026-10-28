"""The [W-10] guard of the owner's window, as a reusable aiohttp middleware (design M7 §8, M11 §10.2).

Viewers are untrusted. A request with an Origin header must come from this very origin (no cross-site WebSocket
hijacking, no request forgery from another site); when the server listens on a loopback address, the Host must
be localhost or an allowed proxy name (no DNS rebinding); anything that is not plain localhost — a non-loopback
bind, or an allowed proxy name in front of a loopback bind — needs the access token, given once as `?token=` and
then kept in a cookie (`mindform_token`: HttpOnly, SameSite=Strict, Secure behind https). The forwarded headers
(`X-Forwarded-Host`, `X-Forwarded-Proto`) of a local reverse proxy (`tailscale serve`) are believed only from a
loopback peer. The Gateway and the module site (`modsite`) share this guard; `not_framed` is the companion
response hook (no page may be framed by another site: a framed page has the server's own origin).
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from urllib.parse import urlsplit

from aiohttp import web

LOOPBACK = ("127.0.0.1", "::1", "localhost")
COOKIE = "mindform_token"
COOKIE_MAX_AGE_S = 180 * 86400


def hostname(host: str) -> str:
    """'Example.org:8770' -> 'example.org', '[::1]:8770' -> '::1'."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def netloc(netloc: str, scheme: str) -> str:
    """Host and port with the scheme's default port left out, for comparing an Origin with a Host."""
    netloc = netloc.strip().lower()
    default = {"https": ":443", "wss": ":443", "http": ":80", "ws": ":80"}.get(scheme.lower(), "")
    return netloc[: -len(default)] if default and netloc.endswith(default) else netloc


def viewer_host(request: web.Request) -> tuple[str, str]:
    """(host as the viewer's browser sees it, scheme). Behind a local reverse proxy (`tailscale serve`) the
    forwarded headers say so; they are only believed from a loopback peer."""
    local_peer = (request.remote or "") in ("127.0.0.1", "::1")
    host = (request.headers.get("X-Forwarded-Host") if local_peer else None) or request.host
    scheme = (request.headers.get("X-Forwarded-Proto") if local_peer else None) or request.scheme
    return host.split(",")[0].strip(), scheme.split(",")[0].strip()


async def not_framed(request: web.Request, response: web.StreamResponse) -> None:
    """No page may be framed by another site [W-10]: a framed page has the server's own origin, so it would pass
    the same-origin check and could be clickjacked (an `on_response_prepare` hook)."""
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    response.headers["X-Frame-Options"] = "DENY"


class Guard:
    """The guard of one server: `host` is the address it listens on, `allowed_hosts` the proxy names it may be
    reached through, `token` the access token (or a callable giving the token in effect, for a server that makes
    one when it starts). `where` and `printed_by` only word the refusals."""

    def __init__(
        self,
        host: str,
        allowed_hosts: tuple[str, ...] = (),
        token: str | Callable[[], str | None] | None = None,
        *,
        where: str = "the studio",
        printed_by: str = "`mindform up`",
    ) -> None:
        self.host = host
        self.allowed_hosts = tuple(allowed_hosts)
        self._token = token
        self.where = where
        self.printed_by = printed_by

    @property
    def on_loopback(self) -> bool:
        return self.host in LOOPBACK

    @property
    def needs_token(self) -> bool:
        """Whether some request to this server will need the token: it is not bound to loopback, or it may be
        reached through a proxy name."""
        return not self.on_loopback or bool(self.allowed_hosts)

    def token(self) -> str | None:
        return self._token() if callable(self._token) else self._token

    @web.middleware
    async def middleware(self, request: web.Request, handler):
        """Same-origin only; on loopback only localhost or an allowed proxy name; a token for anything that is
        not plain localhost."""
        host, scheme = viewer_host(request)
        name = hostname(host)
        on_loopback = self.on_loopback
        if on_loopback and name not in LOOPBACK and name not in self.allowed_hosts:
            raise web.HTTPForbidden(text=f"open {self.where} via localhost (or a host name allowed with --allow-host)")
        origin = request.headers.get("Origin")
        if origin:
            o = urlsplit(origin)
            if netloc(o.netloc, o.scheme) != netloc(host, scheme):
                raise web.HTTPForbidden(text="cross-origin requests are not allowed")
        needs_token = not on_loopback or name not in LOOPBACK
        if needs_token:
            token = self.token()
            given = request.query.get("token") or request.cookies.get(COOKIE)
            if not token or not given or not hmac.compare_digest(given, token):
                raise web.HTTPForbidden(text=f"open the URL with ?token=… printed by {self.printed_by}")
            response = await handler(request)
            if request.query.get("token") and isinstance(response, web.StreamResponse) and not response.prepared:
                response.set_cookie(COOKIE, token, httponly=True, samesite="Strict", secure=scheme == "https",
                                    max_age=COOKIE_MAX_AGE_S)  # fmt: skip
            return response
        return await handler(request)
