import json

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


# Paths that don't require authentication
PUBLIC_PATHS = {"/health", "/v1/models"}


class BearerAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, api_key: str):
        super().__init__(app)
        self.api_key = api_key

    async def dispatch(self, request: Request, call_next):
        # Allow CORS preflight through (handled by CORSMiddleware)
        if request.method == "OPTIONS":
            return await call_next(request)

        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)

        auth_header = request.headers.get("authorization", "")
        if not auth_header.startswith("Bearer "):
            return self._unauthorized("Missing Bearer token")

        token = auth_header[len("Bearer "):]
        if token != self.api_key:
            return self._unauthorized("Invalid API key")

        return await call_next(request)

    @staticmethod
    def _unauthorized(detail: str) -> Response:
        body = json.dumps({
            "error": {
                "message": detail,
                "type": "invalid_request_error",
                "code": "invalid_api_key",
            }
        })
        return Response(content=body, status_code=401, media_type="application/json")
