"""Async client for the socket-activated Allmon3 PAM helper."""

import asyncio
import json
import socket
import struct

SOCKET_PATH = "/run/allmon3-pam/auth.sock"
MAX_FRAME = 32768
MAX_PROMPTS = 5
LOGIN_TIMEOUT = 120
CHECK_TIMEOUT = 5


class PamUnavailable(Exception):
    """The helper could not provide a valid result."""


async def _exchange(reader, writer, request, deadline):
    try:
        message = json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n"
        if len(message) > MAX_FRAME:
            return False
        if asyncio.get_running_loop().time() >= deadline:
            raise PamUnavailable
        async with asyncio.timeout_at(deadline):
            writer.write(message)
            await writer.drain()
            response = json.loads(await reader.readline())
        if not isinstance(response, dict):
            raise PamUnavailable
        status = response.get("status")
        if status in ("ok", "denied"):
            return status == "ok"
        if (
            status == "prompt"
            and isinstance(response.get("prompt"), str)
            and len(response["prompt"]) <= 1024
            and type(response.get("echo")) is bool
        ):
            return response
        raise PamUnavailable
    except (OSError, UnicodeError, ValueError) as exc:
        raise PamUnavailable from exc


class PamChallenge:
    """Single-use prompt backed by an open helper connection."""

    def __init__(self, reader, writer, response, deadline, count):
        self.prompt = response["prompt"]
        self.echo = response["echo"]
        self._reader = reader
        self._writer = writer
        self._deadline = deadline
        self._count = count

    async def answer(self, value):
        writer = self._writer
        self._writer = None
        if writer is None:
            return False
        return await _conversation(
            self._reader, writer, {"answer": value}, self._deadline, self._count
        )

    async def close(self):
        if self._writer is not None:
            self._writer.close()
            self._writer = None


async def _conversation(reader, writer, request, deadline, prompt_count):
    keep_open = False
    try:
        response = await _exchange(reader, writer, request, deadline)
        if isinstance(response, bool):
            return response
        if prompt_count >= MAX_PROMPTS:
            raise PamUnavailable
        result = PamChallenge(reader, writer, response, deadline, prompt_count + 1)
        keep_open = True
        return result
    finally:
        if not keep_open:
            writer.close()


class PamClient:
    def __init__(self, path=SOCKET_PATH):
        self._path = path

    async def _connect(self, deadline):
        writer = None
        try:
            async with asyncio.timeout_at(deadline):
                reader, writer = await asyncio.open_unix_connection(self._path, limit=MAX_FRAME)
            sock = writer.get_extra_info("socket")
            credentials = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            _, uid, _ = struct.unpack("3i", credentials)
            if uid != 0:
                raise PamUnavailable
            return reader, writer
        except (OSError, PamUnavailable) as exc:
            if writer is not None:
                writer.close()
            raise PamUnavailable from exc

    async def start(self, user, password, remote_addr):
        now = asyncio.get_running_loop().time()
        deadline = now + LOGIN_TIMEOUT
        reader, writer = await self._connect(now + CHECK_TIMEOUT)
        return await _conversation(
            reader, writer,
            {"op": "login", "user": user, "password": password, "remote_addr": remote_addr},
            deadline, 0,
        )

    async def check(self, user, remote_addr=""):
        deadline = asyncio.get_running_loop().time() + CHECK_TIMEOUT
        reader, writer = await self._connect(deadline)
        try:
            result = await _exchange(
                reader, writer, {"op": "check", "user": user, "remote_addr": remote_addr}, deadline
            )
            if not isinstance(result, bool):
                raise PamUnavailable
            return result
        finally:
            writer.close()
