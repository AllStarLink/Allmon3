import asyncio
import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import ClientSession, CookieJar
from argon2 import PasswordHasher
from websockets.legacy.server import serve

from asl_allmon import allmon3_server, allmon3_ws_cmd, ami_conn, security


class LoopbackTests(unittest.IsolatedAsyncioTestCase):
    async def asterisk(self, reader, writer):
        try:
            writer.write(b"Asterisk Call Manager/7.0.0\r\n")
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"Response: Success\r\nMessage: Authentication accepted\r\n\r\n")
            command = await reader.readuntil(b"\r\n\r\n")
            if b"core show version" in command:
                writer.write(b"Response: Success\r\nOutput: test version\r\n\r\n")
            else:
                writer.write(b"Response: Success\r\nOutput: partial")
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_command_timeout_recovery_and_logout(self):
        host = "127.0.0.1"
        ami = await self.enterAsyncContext(await asyncio.start_server(self.asterisk, host, 0))
        config = SimpleNamespace(host=host, port=ami.sockets[0].getsockname()[1],
                                 user="test", password="test-key")
        web_config = SimpleNamespace(ws_bind_addr=host, http_port=0)
        nodes = SimpleNamespace(nodes={1234: config}, colo_nodes={1235: 1234})
        command = allmon3_ws_cmd.NodeCmdWS(1234, config, web_config)
        ws = await self.enterAsyncContext(serve(command.handler, host, 0))
        config.cmdport = ws.sockets[0].getsockname()[1]
        with tempfile.TemporaryDirectory() as directory:
            users = Path(directory, "users")
            password = PasswordHasher(time_cost=1, memory_cost=1024).hash("test")
            users.write_text(f"user|pass\noperator|{password}\n")
            restrictions = Path(directory, "restrictions")
            restrictions.write_text("operator|1235\n")
            auth = security.Security(users, restrictions)
        server = allmon3_server.ServerWS(web_config, nodes, auth)
        runner = await server.start_http()
        self.addAsyncCleanup(runner.cleanup)
        port = runner.addresses[0][1]
        client = await self.enterAsyncContext(ClientSession(
            base_url=f"http://{host}:{port}", cookie_jar=CookieJar(unsafe=True)
        ))

        async def request(path, **data):
            async with client.request("POST" if data else "GET", path, data=data or None) as response:
                self.assertEqual(response.status, 200)
                return await response.json(content_type=None)

        self.assertEqual(await request("/login", user="operator", **{"pass": "test"}),
                         {"SUCCESS": "OK"})
        self.assertEqual(await request("/auth/check"), {"SUCCESS": "Logged In"})
        self.assertIn("ERROR", await request("/cmd", node=1234, cmd="core show version"))
        with patch.object(ami_conn, "_COMMAND_TIMEOUT", 0.1), self.assertLogs("asl_allmon", "WARNING"):
            result = await request("/cmd", node=1235, cmd="core show uptime")
            self.assertIn("timed out", result["ERROR"])
        result = await request("/cmd", node=1235, cmd="core show version")
        self.assertIn(b"test version", base64.b64decode(result["SUCCESS"]))
        self.assertEqual(server.pending_commands, 0)
        await request("/auth/logout")
        self.assertFalse(auth.session_db)
        self.assertIn("ERROR", await request("/cmd", node=1235, cmd="core show version"))
