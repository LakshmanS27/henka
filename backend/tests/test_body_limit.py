import httpx
from henka_backend.api.body_limit import BodyLimitMiddleware


async def test_chunked_oversize_is_rejected_before_application():
    called = False

    async def application(scope, receive, send):
        nonlocal called
        called = True

    async def chunks():
        yield b"123456"
        yield b"789012"

    transport = httpx.ASGITransport(app=BodyLimitMiddleware(application, max_bytes=10))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/repositories", content=chunks())
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"
    assert not called


async def test_small_stream_is_replayed_exactly_once():
    observed = []

    async def application(scope, receive, send):
        observed.append(await receive())
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def chunks():
        yield b"abc"
        yield b"def"

    transport = httpx.ASGITransport(app=BodyLimitMiddleware(application, max_bytes=10))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/", content=chunks())
    assert response.status_code == 204
    assert observed == [{"type": "http.request", "body": b"abcdef", "more_body": False}]
