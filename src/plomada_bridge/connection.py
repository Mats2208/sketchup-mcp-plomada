"""The bridge's one persistent socket to the SketchUp extension.

Connects lazily on the first call, says hello with the token, then
multiplexes: writes go out under an asyncio.Lock, one reader task routes
responses to waiting calls by id and progress notifications to callbacks.

Read-only calls retry once on a stale socket. Mutating calls never retry:
after a timeout or a dropped connection the outcome is unknown, and the
error says so instead of replaying the mutation.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

from . import __version__
from .config import BridgeConfig
from .errors import (
    AUTH,
    PROTOCOL,
    Busy,
    ConnectionLost,
    NotResponding,
    OutcomeUnknown,
    SketchUpError,
    Unreachable,
)
from .framing import FrameTooLarge, encode, read_frame

ProgressCallback = Callable[[float, float | None, str | None], Awaitable[None]]


BUSY_STALE_S = 900.0  # s past its limit after which a busy file belongs to a SketchUp that died


def busy_run(config: BridgeConfig) -> dict[str, Any] | None:
    """The execute_ruby this SketchUp is running, from the file its extension keeps while it runs (its pump cannot
    answer then): label, deadline_s, elapsed_s and left_s; None when it runs none."""
    try:
        info = json.loads((config.data_dir / "busy" / f"{config.port}.json").read_text(encoding="utf-8"))
        limit = float(info["deadline_s"])
        elapsed = max(0.0, time.time() - float(info["started"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if elapsed > limit + BUSY_STALE_S:
        return None
    return {
        "method": info.get("method"),
        "label": info.get("label"),
        "deadline_s": limit,
        "elapsed_s": round(elapsed, 1),
        "left_s": round(max(0.0, limit - elapsed), 1),
    }


class SketchUpClient:
    def __init__(self, config: BridgeConfig) -> None:
        self.config = config
        self._lock = asyncio.Lock()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._progress: dict[int, ProgressCallback] = {}
        self._ids = itertools.count(1)
        self.hello: dict[str, Any] | None = None

    # --- connection ------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._read_task is not None and not self._read_task.done() and self.hello is not None

    def _silent(self) -> NotResponding:
        """Why nothing answered: a run in progress, or (most likely) a dialog."""
        busy = busy_run(self.config)
        return Busy(busy) if busy else NotResponding()

    async def _answer(
        self, future: asyncio.Future[dict[str, Any]], limit: float, patient: bool = True
    ) -> dict[str, Any]:
        """Waits for an answer; a patient wait goes on while SketchUp runs somebody's execute_ruby."""
        while True:
            done, _ = await asyncio.wait({future}, timeout=limit)
            if done:
                return future.result()
            busy = busy_run(self.config) if patient else None
            if busy is None or busy["left_s"] <= 0:
                raise TimeoutError
            limit = busy["left_s"] + self.config.read_timeout_s

    async def ensure_connected(self, patient: bool = True) -> dict[str, Any]:
        if self.connected and self.hello is not None:
            return self.hello
        async with self._lock:
            if self.connected and self.hello is not None:
                return self.hello
            await self._drop()
            loop = asyncio.get_running_loop()
            deadline = loop.time() + self.config.connect_timeout_s
            try:
                return await self._connect(deadline, patient)
            except BaseException:
                await self._drop()
                raise

    async def _connect(self, deadline: float, patient: bool) -> dict[str, Any]:
        """TCP connect, then hello, both within the connect timeout. A blocked
        SketchUp still completes the TCP handshake (the kernel queues the
        connection), so only an unanswered hello means "not responding"; a
        connect that is refused or never completes means nothing listens."""
        cfg = self.config
        loop = asyncio.get_running_loop()
        hint = "start SketchUp with the Plomada extension enabled (Extensions > Extension Manager) and retry."
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(cfg.host, cfg.port), timeout=max(0.01, deadline - loop.time())
            )
        except TimeoutError:
            raise Unreachable(f"nothing accepted a connection on {cfg.host}:{cfg.port}; {hint}") from None
        except OSError as exc:
            raise Unreachable(
                f"SketchUp is not reachable on {cfg.host}:{cfg.port} ({exc.strerror or exc}): {hint}"
            ) from None
        self._reader, self._writer = reader, writer
        token = self._read_token()
        hello_id = next(self._ids)
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[hello_id] = future
        self._read_task = asyncio.create_task(self._read_loop(reader), name="plomada-reader")
        writer.write(
            encode(
                {
                    "jsonrpc": "2.0",
                    "id": hello_id,
                    "method": "hello",
                    "params": {"protocol": cfg.protocol, "client_version": __version__, "token": token},
                },
                cfg.max_frame_bytes,
            )
        )
        await writer.drain()
        try:
            reply = await self._answer(future, max(0.01, deadline - loop.time()), patient)
        except TimeoutError:
            self._pending.pop(hello_id, None)
            raise self._silent() from None
        if "error" in reply:
            err = reply["error"]
            await self._drop()
            raise SketchUpError(err.get("code", PROTOCOL), err.get("message", "hello refused"), err.get("data"))
        if not isinstance(reply.get("result"), dict):  # whatever it is (even this socket's own echo), not Plomada
            await self._drop()
            raise Unreachable(f"what answers on {cfg.host}:{cfg.port} is not Plomada; {hint}")
        self.hello = reply["result"]
        return self.hello

    def _read_token(self) -> str:
        path = self.config.token_path
        try:
            return path.read_text(encoding="ascii").strip()
        except OSError:
            raise SketchUpError(
                AUTH,
                f"no token file at {path}; SketchUp writes it the first time the Plomada extension loads",
            ) from None

    async def _read_loop(self, reader: asyncio.StreamReader) -> None:
        try:
            while True:
                msg = await read_frame(reader, self.config.max_frame_bytes)
                if "method" in msg and "id" not in msg:
                    await self._notify(msg)
                    continue
                future = self._pending.pop(msg.get("id"), None)  # type: ignore[arg-type]
                if future is not None and not future.done():
                    future.set_result(msg)
        except (asyncio.IncompleteReadError, ConnectionError, OSError, FrameTooLarge, ValueError):
            pass
        finally:
            self.hello = None
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ConnectionLost("the connection to SketchUp closed"))
            self._pending.clear()

    async def _notify(self, msg: dict[str, Any]) -> None:
        if msg.get("method") != "progress":
            return
        params = msg.get("params") or {}
        callback = self._progress.get(params.get("id"))
        if callback is None:
            return
        with contextlib.suppress(Exception):
            await callback(params.get("progress", 0), params.get("total"), params.get("message"))

    async def _drop(self) -> None:
        self.hello = None
        task, self._read_task = self._read_task, None
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def close(self) -> None:
        async with self._lock:
            await self._drop()

    # --- calls -------------------------------------------------------------------

    async def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        read_only: bool,
        timeout: float | None = None,
        deadline_ms: int | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> Any:
        """One request. Read-only calls reconnect and retry once on a stale
        socket; mutations raise OutcomeUnknown instead of replaying. A read
        that names its own timeout does not wait for a running execute_ruby."""
        cfg = self.config
        if read_only:
            limit = timeout if timeout is not None else cfg.read_timeout_s
        else:
            deadline_ms = deadline_ms or cfg.default_deadline_ms
            limit = deadline_ms / 1000.0 + cfg.mutation_grace_s
        for attempt in (0, 1):
            patient = not read_only or timeout is None
            await self.ensure_connected(patient)
            req_id = next(self._ids)
            future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            self._pending[req_id] = future
            if on_progress is not None:
                self._progress[req_id] = on_progress
            message: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            if deadline_ms is not None:
                message["deadline_ms"] = deadline_ms
            try:
                frame = encode(message, cfg.max_frame_bytes)
                async with self._lock:
                    if self._writer is None:
                        raise ConnectionLost("the connection to SketchUp closed")
                    self._writer.write(frame)
                    await self._writer.drain()
                reply = await self._answer(future, limit, patient)
            except TimeoutError:  # before OSError: TimeoutError is an OSError since Python 3.11
                self._pending.pop(req_id, None)
                if read_only:
                    raise self._silent() from None
                await self._send_cancel(req_id)
                if busy := busy_run(cfg):
                    raise OutcomeUnknown(
                        f"{Busy(busy)}. {method} has not answered, so its outcome is unknown: once status answers, "
                        "job_status (in the toolbox) lists how it ended. It was not replayed."
                    ) from None
                raise OutcomeUnknown(
                    f"{method} did not answer within {limit:.0f} s, so its outcome is unknown. Call "
                    "status, then look at the model, before retrying; it was not replayed."
                ) from None
            except (ConnectionLost, ConnectionError, OSError) as exc:
                self._pending.pop(req_id, None)
                await self._reset()
                if read_only and attempt == 0:
                    continue
                if read_only:
                    raise ConnectionLost(f"the connection to SketchUp dropped during {method}; retry") from exc
                raise OutcomeUnknown(
                    f"The connection to SketchUp dropped during {method}, so its outcome is unknown. "
                    "Call status, then look at the model, before retrying; it was not replayed."
                ) from exc
            except asyncio.CancelledError:
                self._pending.pop(req_id, None)
                if not read_only:
                    await asyncio.shield(self._send_cancel(req_id))
                raise
            finally:
                self._progress.pop(req_id, None)
            if "error" in reply:
                err = reply["error"]
                raise SketchUpError(err.get("code", -32000), err.get("message", "error"), err.get("data"))
            return reply.get("result")
        raise ConnectionLost(f"{method} could not reach SketchUp")  # pragma: no cover

    async def _reset(self) -> None:
        async with self._lock:
            await self._drop()

    async def _send_cancel(self, target: int) -> None:
        """Best effort: ask the extension to drop or stop a request we gave up on."""
        if not self.connected or self._writer is None:
            return
        frame = encode(
            {"jsonrpc": "2.0", "id": next(self._ids), "method": "cancel", "params": {"id": target}},
            self.config.max_frame_bytes,
        )
        with contextlib.suppress(Exception):
            async with self._lock:
                self._writer.write(frame)
                await self._writer.drain()


async def check_hello(client: SketchUpClient) -> dict[str, Any]:
    """Connects (if needed) and returns the hello answer; used by status."""
    hello = await client.ensure_connected()
    if hello.get("protocol") != client.config.protocol:
        raise SketchUpError(PROTOCOL, f"extension speaks protocol {hello.get('protocol')}")
    return hello
