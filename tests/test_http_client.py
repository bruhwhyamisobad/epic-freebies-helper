import asyncio

import httpx

from extensions import http_client


def test_shared_http_client_is_reused_and_closed(monkeypatch):
    created = []

    class FakeClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.closed = False

        @property
        def is_closed(self):
            return self.closed

        async def aclose(self):
            self.closed = True

    def make_client(**kwargs):
        client = FakeClient(**kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(http_client, "_client", None)
    monkeypatch.setattr(httpx, "AsyncClient", make_client)

    first = asyncio.run(http_client.get_async_client())
    second = asyncio.run(http_client.get_async_client())

    assert first is second
    assert len(created) == 1
    assert created[0].kwargs["limits"].max_connections == 30
    assert created[0].kwargs["limits"].max_keepalive_connections == 10

    asyncio.run(http_client.close_async_client())

    assert first.is_closed
    assert http_client._client is None


def test_shared_http_client_is_recreated_after_external_close(monkeypatch):
    created = []

    class FakeClient:
        def __init__(self, **kwargs):
            self.closed = False

        @property
        def is_closed(self):
            return self.closed

        async def aclose(self):
            self.closed = True

    def make_client(**kwargs):
        client = FakeClient(**kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(http_client, "_client", None)
    monkeypatch.setattr(httpx, "AsyncClient", make_client)

    first = asyncio.run(http_client.get_async_client())
    first.closed = True
    second = asyncio.run(http_client.get_async_client())

    assert second is not first
    assert len(created) == 2
    asyncio.run(http_client.close_async_client())
