"""A browser must ask again for every JSON answer: after Back it showed an old one otherwise."""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

NO_STORE = {"Cache-Control": "no-store"}


class NoStoreMiddleware:
    """JSON and problem answers only. Media, pictures and files keep their own caching."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def send_uncached(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                media_type = headers.get("Content-Type", "").partition(";")[0]

                if media_type == "application/json" or media_type.endswith("+json"):
                    headers.setdefault("Cache-Control", NO_STORE["Cache-Control"])

            await send(message)

        await self._app(scope, receive, send_uncached)
