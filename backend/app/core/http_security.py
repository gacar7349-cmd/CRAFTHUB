"""HTTP security policy shared by the CraftHub application."""

from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse

from backend.app.core.config import get_settings


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def request_origin_allowed(request: Request) -> bool:
    settings = get_settings()
    origin = request.headers.get("origin")
    if not origin:
        referer = request.headers.get("referer")
        if not referer:
            return True
        referer_url = urlparse(referer)
        if not referer_url.scheme or not referer_url.netloc:
            return False
        origin = f"{referer_url.scheme}://{referer_url.netloc}"
    normalized = origin.rstrip("/")
    if normalized in {item.rstrip("/") for item in settings.cors_origins}:
        return True
    origin_host = urlparse(normalized).netloc.lower()
    request_host = request.headers.get("host", "").lower()
    forwarded_host = request.headers.get("x-forwarded-host", "").split(",", 1)[0].strip().lower()
    return bool(origin_host and origin_host in {request_host, forwarded_host})


def apply_security_headers(response, request: Request):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    settings = get_settings()
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.environment == "production":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


async def security_middleware(request: Request, call_next):
    if request.method not in SAFE_METHODS and not request_origin_allowed(request):
        return apply_security_headers(
            JSONResponse(status_code=403, content={"detail": "Ungültige Anfragequelle."}),
            request,
        )
    return apply_security_headers(await call_next(request), request)
