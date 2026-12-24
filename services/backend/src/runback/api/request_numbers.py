"""`X-Request-Number`: a change that is sent again is answered, not done again (D44, rule 380).

Runs inside `SessionBeforeBodyMiddleware`, so a kept answer is only looked up after the session and
CSRF checks, and only for the same session, route and contents.

Setup, sign-in and password reset have no session yet, and their answer is a sign-in that cannot be
sent again. A repeat of one that worked runs again with `state.repeats_sign_in` set: the route checks
the password once more and replaces the sign-in of the first try (`state.replaces_sign_in`, when known),
without changing anything else.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import SQLAlchemyError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from runback.api.problems import app_error_response, database_error_response
from runback.core import request_results
from runback.core.db import Json
from runback.core.errors import AppError, Conflict, InvalidRequest, Unavailable

logger = logging.getLogger(__name__)

REQUEST_NUMBER_HEADER = "X-Request-Number"

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# How often and how long a second request looks whether the first one ended. The page gives up after
# 10 seconds, so the answer that it is still busy has to come before that.
POLL_SECONDS = 0.2
WAIT_SECONDS = 7


class RequestTooLarge(AppError):
    status = 413
    code = "content_too_large"
    title = "Too much at once"


class RequestNumberMiddleware:
    def __init__(self, app: ASGIApp, *, sign_in_paths: frozenset[str], max_body_bytes: int) -> None:
        self._app = app
        self._sign_in_paths = sign_in_paths
        self._max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS:
            await self._app(scope, receive, send)
            return

        request = Request(scope)
        typed_number = request.headers.get(REQUEST_NUMBER_HEADER)
        session_id = scope.get("state", {}).get("auth_session_id")
        is_sign_in = scope["path"] in self._sign_in_paths

        # Without a session only the sign-in calls keep anything.
        if typed_number is None or (session_id is None and not is_sign_in):
            await self._app(scope, receive, send)
            return

        try:
            number = _parse_number(typed_number)
            body = await self._read_body(receive)
            route = f"{scope['method']} {scope['path']}"
            body_hash = request_results.fingerprint(
                session_id=session_id, route=route, query=scope["query_string"], body=body
            )
            claim = await _claim_or_wait(number, route, body_hash, is_sign_in=is_sign_in)
        except AppError as error:
            await app_error_response(request, error)(scope, receive, send)
            return
        except SQLAlchemyError as error:
            await database_error_response(request, error)(scope, receive, send)
            return

        replayed = _replay_body(body, receive)

        # `_claim_or_wait` keeps the number reserved for what still has to run.
        if claim.outcome == "claimed":
            try:
                await self._run_once(number, scope, replayed, send, is_sign_in)
            finally:
                request_results.release(number)
        elif is_sign_in:
            try:
                await self._repeat_sign_in(number, scope, replayed, send, claim)
            finally:
                request_results.release(number)
        else:
            request_results.release(number)
            await _stored_response(claim)(scope, receive, send)

    async def _run_once(
        self, number: UUID, scope: Scope, receive: Receive, send: Send, is_sign_in: bool
    ) -> None:
        """Runs the request and keeps its answer before the browser gets it."""
        messages: list[Message] = []

        async def hold(message: Message) -> None:
            messages.append(message)

        try:
            with request_results.running(number):
                await self._app(scope, receive, hold)
        except Exception:
            await _settle(number, request_results.forget, number)
            raise

        status_code = next(item["status"] for item in messages if item["type"] == "http.response.start")
        answer = _answer_to_keep(scope, messages, is_sign_in)

        if 200 <= status_code < 300 and answer is not None:
            stored = await _settle(
                number, request_results.finish, number, status_code=status_code, answer=answer
            )

            if not stored:
                request_results.keep_for_later(number, status_code=status_code, answer=answer)
        else:
            await _settle(number, request_results.forget, number)

        for message in messages:
            await send(message)

    async def _repeat_sign_in(
        self, number: UUID, scope: Scope, receive: Receive, send: Send, claim: request_results.Claim
    ) -> None:
        state = scope.setdefault("state", {})
        state["repeats_sign_in"] = True
        state["replaces_sign_in"] = None

        if claim.answer is not None:
            state["replaces_sign_in"] = UUID(claim.answer["session_id"])

        async def keep_the_new_one(message: Message) -> None:
            # So that another repeat replaces this sign-in, not the one that has ended already. A repeat
            # that fails leaves the row: the first try did work.
            session_id = state.get("signed_in_session_id")

            if message["type"] == "http.response.start" and session_id is not None:
                answer = {"session_id": str(session_id)}
                await _settle(number, request_results.replace_answer, number, answer)

            await send(message)

        await self._app(scope, receive, keep_the_new_one)

    async def _read_body(self, receive: Receive) -> bytes:
        body = bytearray()

        while True:
            message = await receive()

            # The browser went away before it had sent everything: nothing may be done with a part.
            if message["type"] == "http.disconnect":
                raise InvalidRequest("The request did not arrive completely.", code="request_incomplete")

            body += message.get("body", b"")

            if len(body) > self._max_body_bytes:
                raise RequestTooLarge("This is more than Runback accepts in one go.")

            if not message.get("more_body", False):
                return bytes(body)


def _parse_number(typed: str) -> UUID:
    try:
        return UUID(hex=typed)
    except ValueError:
        raise InvalidRequest("The request number is not valid.", code="invalid_request_number") from None


async def _claim_or_wait(
    number: UUID, route: str, body_hash: str, *, is_sign_in: bool
) -> request_results.Claim:
    """Returns with the number still reserved when something has to run."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT_SECONDS

    while True:
        if request_results.reserve(number):
            claim = None

            try:
                claim = await run_in_threadpool(request_results.claim, number, route, body_hash)
            finally:
                runs = claim is not None and (
                    claim.outcome == "claimed" or (is_sign_in and claim.outcome in ("done", "saved"))
                )

                if not runs:
                    request_results.release(number)

            if claim.outcome == "other_request":
                raise Conflict(
                    "This was sent before with other contents. Reload the page to see what was saved.",
                    code="request_number_used",
                )

            if claim.outcome == "unknown":
                raise Conflict(
                    "Runback restarted meanwhile. Reload the page to see what was saved.",
                    code="request_result_unknown",
                )

            if claim.outcome == "saved" and not is_sign_in:
                raise Conflict(
                    "This was saved, but the answer got lost. Reload the page to see it.",
                    code="request_result_unknown",
                )

            if claim.outcome != "running":
                return claim

        if loop.time() >= deadline:
            raise Unavailable("Runback is still busy with this.", code="request_still_running")

        await asyncio.sleep(POLL_SECONDS)


async def _settle(number: UUID, action: Callable[..., None], *args: Any, **kwargs: Any) -> bool:
    """The change is made or refused by now, so a failure here must not turn the answer around."""
    try:
        await run_in_threadpool(action, *args, **kwargs)
    except SQLAlchemyError:
        logger.exception("The result of a request could not be stored")

        return False

    return True


def _replay_body(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def replay() -> Message:
        nonlocal sent

        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        return await receive()

    return replay


def _answer_to_keep(scope: Scope, messages: list[Message], is_sign_in: bool) -> Json | None:
    """None when there is nothing that could be given again."""
    if is_sign_in:
        session_id = scope.get("state", {}).get("signed_in_session_id")

        return None if session_id is None else {"session_id": str(session_id)}

    body = b"".join(item.get("body", b"") for item in messages if item["type"] == "http.response.body")

    # Changes answer with JSON or nothing. Headers are not kept, so no cookie ever is.
    return {"body": body.decode("utf-8", "replace")}


def _stored_response(claim: request_results.Claim) -> Response:
    assert claim.answer is not None and claim.status_code is not None

    body = claim.answer["body"]

    return Response(
        content=body, status_code=claim.status_code, media_type="application/json" if body else None
    )
