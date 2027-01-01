"""Real HTTP, WebSocket and AMI lifecycle regression tests."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import ClientSession
from websockets.legacy.client import connect
from websockets.legacy.server import serve

from asl_allmon import allmon3_server, allmon3_ws_cmd, ami_conn, security


class AvailabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.release = asyncio.Event()
        self.started = 0
        self.closed = 0
        self.fail = False
        listener = await self.enterAsyncContext(await asyncio.start_server(self.ami, "127.0.0.1", 0))
        self.workers = []
        self.configs = {}
        for number in (2000, 2001):
            config = SimpleNamespace(host="127.0.0.1", port=listener.sockets[0].getsockname()[1],
                                     user="test", password="test", command_token="test-token")
            worker = allmon3_ws_cmd.NodeCmdWS(number, config, None)
            ws = await self.enterAsyncContext(serve(worker.handler, "127.0.0.1", 0))
            config.cmdport = ws.sockets[0].getsockname()[1]
            self.workers.append(worker)
            self.configs[number] = config
        self.addCleanup(self.release.set)

    async def ami(self, reader, writer):
        try:
            writer.write(b"Asterisk Call Manager/7.0\r\n")
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"Response: Success\r\n\r\n")
            await reader.readuntil(b"\r\n\r\n")
            self.started += 1
            await self.release.wait()
            if not self.fail:
                writer.write(b"Response: Success\r\nOutput: completed\r\n\r\n")
                await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            self.closed += 1

    async def until(self, predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(.01)

    async def command(self, index=0, send=True):
        ws = await connect(f"ws://127.0.0.1:{self.configs[2000 + index].cmdport}")
        if send:
            await ws.send("rpt stats 2000")
        return ws

    async def test_global_saturation_failure_and_recovery(self):
        with patch.object(allmon3_ws_cmd.NodeCmdWS, "MAX_ACTIVE_GLOBAL", 2):
            first, second = await asyncio.gather(self.command(0), self.command(1))
            try:
                await self.until(lambda: self.started == 2)
                rejected = await self.command(send=False)
                self.assertIn("capacity exhausted", await rejected.recv())
                await rejected.close()
                await first.close()
                await second.close()
                self.assertEqual(allmon3_ws_cmd.NodeCmdWS.active_global, 2)
                self.fail = True
                self.release.set()
                await self.until(lambda: allmon3_ws_cmd.NodeCmdWS.active_global == 0)
                self.assertEqual(self.closed, 2)
                self.fail = False
                recovered = await self.command(1)
                self.assertNotIn("ERR:", await recovered.recv())
                await recovered.close()
            finally:
                self.release.set()
                await first.close()
                await second.close()

    async def test_timeout_retains_slot_through_ami_cleanup(self):
        worker = self.workers[0]
        worker.MAX_ACTIVE = 1
        cleanup = asyncio.Event()
        entered_cleanup = asyncio.Event()
        original = ami_conn.AMI.close
        async def slow_cleanup(ami):
            entered_cleanup.set()
            await cleanup.wait()
            await original(ami)
        with patch.object(ami_conn, "_COMMAND_TIMEOUT", .1), patch.object(ami_conn.AMI, "close", slow_cleanup):
            client = await self.command()
            try:
                await asyncio.wait_for(entered_cleanup.wait(), 2)
                await client.close()
                self.assertEqual(worker.active, 1)
                rejected = await self.command(send=False)
                self.assertIn("capacity exhausted", await rejected.recv())
                await rejected.close()
            finally:
                cleanup.set()
                self.release.set()
                await client.close()
            await self.until(lambda: worker.active == 0)
        recovered = await self.command()
        self.assertNotIn("ERR:", await recovered.recv())
        await recovered.close()

    async def test_real_http_disconnect_and_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            users, restrictions = Path(directory, "users"), Path(directory, "restrictions")
            users.write_text("operator|placeholder\n")
            restrictions.touch()
            auth = security.Security(users, restrictions)
            session = auth.create_session("operator", "local", False, auth.fingerprint("local", "operator"))
            server = allmon3_server.ServerWS(SimpleNamespace(http_port=0),
                SimpleNamespace(nodes=self.configs, colo_nodes={}), auth)
            runner = await server.start_http()
            try:
                port = runner.addresses[0][1]
                origin = f"http://127.0.0.1:{port}"
                body = b"node=2000&cmd=rpt+stats+2000"
                headers = (f"POST /cmd HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: {origin}\r\n"
                           f"X-CSRF-Token: {session.csrf}\r\nCookie: allmon3_session_http={session.session_id}; "
                           f"allmon3_csrf_http={session.csrf}\r\nContent-Type: application/x-www-form-urlencoded\r\n"
                           f"Content-Length: {len(body)}\r\n\r\n").encode()
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(headers + body)
                await writer.drain()
                await self.until(lambda: self.started == 1)
                writer.transport.abort()
                self.assertEqual(self.workers[0].active, 1)
                self.release.set()
                await self.until(lambda: self.workers[0].active == 0 and server.pending_commands == 0)
                async with ClientSession() as client:
                    async with client.post(origin + "/cmd", data=body, headers={
                        "Origin": origin, "X-CSRF-Token": session.csrf,
                        "Cookie": f"allmon3_session_http={session.session_id}; allmon3_csrf_http={session.csrf}",
                        "Content-Type": "application/x-www-form-urlencoded",
                    }) as response:
                        self.assertEqual(response.status, 200)
            finally:
                self.release.set()
                await runner.cleanup()
