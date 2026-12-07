from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from src.application.errors import AuthError, PermissionDenied
from src.config.settings import Settings
from src.infrastructure.auth.context import (
    AuthContext,
    fetch_memberships,
    fetch_user,
    select_active_role,
)

PUBLIC_PATHS: Iterable[str] = (
    "/api/v1/health",
    "/api/v1/auth/login",
    "/api/v1/auth/signin",
    "/api/v1/auth/forgot-password",
    "/api/v1/auth/reset-password",
    "/api/v1/auth/set-password",
    "/api/v1/auth/register-tenant",  # Protected by X-Bootstrap-Key header
    "/api/v1/auth/refresh",
    "/api/v1/auth/logout",
    "/api/v1/auth/my-tenants",
    "/api/v1/auth/profile",
    "/api/v1/access-requests",
    "/api/v1/mobile",  # Mobile update endpoints (no auth required)
    "/api/v1/scale/sync",  # ESP32 scale device sync (API key auth)
    "/api/v1/scale/config",  # ESP32 scale device config (API key auth)
    "/api/v1/scale/pair",  # ESP32 scale device pairing (PIN auth)
    # memberships is admin-only and requires tenant header; do not list here
    "/docs",
    "/openapi.json",
    "/redoc",
)


def is_public_path(path: str) -> bool:
    """A public path itself or anything below it: `/api/v1/health` and
    `/api/v1/health/...`, but not `/api/v1/health-records`."""
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in PUBLIC_PATHS)


def route_exists(app, scope) -> bool:
    """Whether any route of the app matches the path (any method).

    Unknown paths answer 404 before authentication: a 401 there made the
    client believe the session had expired and log the user out.

    A path that only matches with the trailing slash added or removed exists
    too: the router answers it with a 307 redirect (`/animals` -> `/animals/`),
    as it always did.
    """
    from starlette.routing import Match

    def matches(candidate) -> bool:
        for route in getattr(app, "routes", []):
            match, _ = route.matches(candidate)
            if match != Match.NONE:
                return True
        return False

    if matches(scope):
        return True
    path = scope.get("path", "")
    if scope.get("type") != "http" or path in ("", "/"):
        return False
    toggled = path.rstrip("/") if path.endswith("/") else path + "/"
    return matches({**scope, "path": toggled})


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, *, settings: Settings) -> None:
        super().__init__(app)
        self.settings = settings

    async def dispatch(self, request: Request, call_next) -> Response:
        # Let CORS preflight pass without auth checks
        if request.method == "OPTIONS":
            return await call_next(request)
        if is_public_path(request.url.path):
            return await call_next(request)
        if not route_exists(request.app, request.scope):
            return JSONResponse(
                status_code=404, content={"code": "not_found", "message": "Not Found"}
            )

        try:
            authorization = request.headers.get("Authorization")
            if not authorization:
                raise AuthError("Missing Authorization header")
            scheme, _, token = authorization.partition(" ")
            if scheme.lower() != "bearer" or not token:
                raise AuthError("Invalid Authorization header")
            tenant_value = request.headers.get(self.settings.tenant_header)
            if not tenant_value:
                raise PermissionDenied("Missing tenant header")
            try:
                tenant_id = UUID(tenant_value)
            except ValueError as exc:
                raise PermissionDenied("Invalid tenant identifier") from exc
            jwt_service = getattr(request.app.state, "jwt_service", None)
            if jwt_service is None:
                raise RuntimeError("JWT service not configured")
            claims = jwt_service.decode(token)

            subject = claims.get("sub")
            if not subject:
                raise AuthError("Token missing subject")
            try:
                user_id = UUID(str(subject))
            except ValueError as exc:
                raise AuthError("Token subject is not a valid UUID") from exc
            session_factory = getattr(request.app.state, "session_factory", None)
            if session_factory is None:
                raise RuntimeError("Session factory not configured")
            async with session_factory() as session:
                user = await fetch_user(session, user_id)
                if not user or not user.is_active:
                    raise AuthError("Inactive or missing user")
                memberships = await fetch_memberships(session, user_id)
            role = select_active_role(memberships, tenant_id)
            request.state.auth_context = AuthContext(
                user_id=user_id,
                email=user.email,
                tenant_id=tenant_id,
                role=role,
                memberships=memberships,
                claims=claims,
            )
            return await call_next(request)
        except (AuthError, PermissionDenied) as exc:
            payload = {"code": exc.code, "message": exc.message}
            if hasattr(exc, "details") and exc.details is not None:
                payload["details"] = exc.details
            return JSONResponse(status_code=exc.status_code, content=payload)
