"""Bound streamed request bodies before JSON parsing or dependency resolution."""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int = 1_000_000):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return

        async def reject(status: int, code: str, message: str) -> None:
            await JSONResponse({"error": {"code": code, "message": message}}, status_code=status)(
                scope, receive, send
            )

        header = dict(scope.get("headers", [])).get(b"content-length")
        if header is not None:
            try:
                declared = int(header)
                if declared < 0:
                    raise ValueError
            except ValueError:
                await reject(400, "invalid_content_length", "Invalid request length")
                return
            if declared > self.max_bytes:
                await reject(413, "request_too_large", "Request exceeds one megabyte")
                return

        chunks: list[bytes] = []
        total = 0
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunk = event.get("body", b"")
            total += len(chunk)
            if total > self.max_bytes:
                await reject(413, "request_too_large", "Request exceeds one megabyte")
                return
            chunks.append(chunk)
            if not event.get("more_body", False):
                break
        body = b"".join(chunks)
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
