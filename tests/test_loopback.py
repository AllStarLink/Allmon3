import asyncio
import base64
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession, CookieJar
from argon2 import PasswordHasher
from websockets.exceptions import InvalidStatusCode
from websockets.legacy.client import connect
from websockets.legacy.server import serve

from asl_allmon import allmon3_server, allmon3_ws_cmd, allmon3_ws_voter, ami_conn, security


class VoterLoopbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_and_websocket_protocol(self):
        host = "127.0.0.1"
        protocol = "allmon3.voter.v1"
        node = 1999
        config = SimpleNamespace(
            host=host, port=5038, user="test", password="test-key",
            voterports={node: 0, 2000: 16703}, vpollinterval=0.25,
        )
        web_config = SimpleNamespace(ws_bind_addr=host, http_port=0, voter_titles={node: "Hill"})
        nodes = SimpleNamespace(nodes={node: config}, colo_nodes={2000: node})
        stream = allmon3_ws_voter.NodeVoterWS(node, config, web_config)
        ami = AsyncMock()
        ami.asl_create_connection.return_value = True
        ami.asl_cmd_response.return_value = (
            "Response: Success\r\nNode: 1999\r\nVoted: Hill\r\n"
            "Client: Hill Inactive\r\nClient: Local Mix\r\nRSSI: 82\r\n\r\n"
        )
        port_ready = asyncio.get_running_loop().create_future()

        @asynccontextmanager
        async def capture_listener(*args, **kwargs):
            async with serve(*args, **kwargs) as server:
                port_ready.set_result(server.sockets[0].getsockname()[1])
                yield server

        with (
            patch.object(allmon3_ws_voter.ami_conn, "AMI", return_value=ami),
            patch.object(allmon3_ws_voter, "serve", side_effect=capture_listener),
            patch.object(stream.voter_ws, "handler", wraps=stream.voter_ws.handler) as handler,
        ):
            task = asyncio.create_task(stream.main())
            try:
                port = await asyncio.wait_for(port_ready, 2)
                config.voterports[node] = port
                server = allmon3_server.ServerWS(web_config, nodes, SimpleNamespace())
                runner = await server.start_http()
                try:
                    async with ClientSession(base_url=f"http://{host}:{runner.addresses[0][1]}") as client:
                        for voter, expected_port, title in ((node, port, "Hill"), (2000, 16703, "Voter 2000")):
                            async with client.get(f"/node/{voter}/voter") as response:
                                self.assertEqual(response.status, 200)
                                self.assertEqual((await response.json(content_type=None))["SUCCESS"], {
                                    "voterport": expected_port, "votertitle": title,
                                    "voterSchema": 1, "pollSeconds": 0.25,
                                })
                        async with client.get("/node/987654/voter") as response:
                            self.assertEqual(response.status, 404)
                finally:
                    await runner.cleanup()

                url = f"ws://{host}:{port}"
                for offers in (None, ["allmon3.voter.v2"]):
                    with self.subTest(offers=offers):
                        with self.assertRaises(InvalidStatusCode):
                            async with connect(url, subprotocols=offers, open_timeout=2):
                                self.fail("Incompatible voter connection upgraded")
                handler.assert_not_awaited()
                ami.asl_cmd_response.assert_not_awaited()
                self.assertFalse(stream.voter_ws.subscribers)

                async with connect(url, subprotocols=[protocol], open_timeout=2) as ws:
                    self.assertEqual(ws.subprotocol, protocol)
                    frame = await asyncio.wait_for(ws.recv(), 2)
                    self.assertIsInstance(frame, str)
                    self.assertEqual(json.loads(frame), {
                        "version": 1, "node": node, "state": "ok", "clients": [
                            {"id": "Hill Inactive", "label": "Hill", "rssi": None,
                             "voted": True, "mix": False, "inactive": True},
                            {"id": "Local Mix", "label": "Local", "rssi": 82,
                             "voted": False, "mix": True, "inactive": False},
                        ],
                    })
                handler.assert_awaited_once()
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass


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
                                 user="test", password="test-key", command_token="loopback-test-token")
        web_config = SimpleNamespace(ws_bind_addr=host, http_port=0)
        nodes = SimpleNamespace(nodes={1234: config}, colo_nodes={1235: 1234})
        command = allmon3_ws_cmd.NodeCmdWS(1234, config, web_config)
        ws = await self.enterAsyncContext(serve(command.handler, host, 0, process_request=command.authorize))
        config.cmdport = ws.sockets[0].getsockname()[1]
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        users = Path(temporary.name, "users")
        password = PasswordHasher(time_cost=1, memory_cost=1024).hash("test")
        users.write_text(f"user|pass\noperator|{password}\n")
        restrictions = Path(temporary.name, "restrictions")
        restrictions.write_text("operator|1235\n")
        auth = security.Security(users, restrictions)
        with self.assertRaises(InvalidStatusCode):
            async with connect(f"ws://{host}:{config.cmdport}", open_timeout=2):
                self.fail("Anonymous command listener upgraded")
        server = allmon3_server.ServerWS(web_config, nodes, auth)
        runner = await server.start_http()
        self.addAsyncCleanup(runner.cleanup)
        port = runner.addresses[0][1]
        client = await self.enterAsyncContext(ClientSession(
            base_url=f"http://{host}:{port}", cookie_jar=CookieJar(unsafe=True)
        ))

        origin = f"http://{host}:{port}"
        csrf = None

        async def request(path, *, method="GET", status=200, **data):
            nonlocal csrf
            headers = {"Origin": origin, "X-CSRF-Token": csrf} if csrf else {}
            async with client.request(method, path, data=data or None, headers=headers) as response:
                self.assertEqual(response.status, status)
                result = await response.json(content_type=None)
                if isinstance(result.get("SUCCESS"), dict):
                    csrf = result["SUCCESS"]["csrf"]
                return result

        self.assertFalse((await request("/auth/check"))["SUCCESS"]["authenticated"])
        self.assertTrue((await request("/login", method="POST", user="operator",
                                       **{"pass": "test"}))["SUCCESS"]["authenticated"])
        self.assertTrue((await request("/auth/check"))["SUCCESS"]["authenticated"])
        self.assertIn("ERROR", await request("/cmd", method="POST", status=403,
                                             node=1234, cmd="core show version"))
        with patch.object(ami_conn, "_COMMAND_TIMEOUT", 0.1), self.assertLogs("asl_allmon", "WARNING"):
            result = await request("/cmd", method="POST", status=503, node=1235, cmd="core show uptime")
            self.assertEqual(result["code"], "outcome_unknown")
        result = await request("/cmd", method="POST", node=1235, cmd="core show version")
        self.assertIn(b"test version", base64.b64decode(result["SUCCESS"]))
        self.assertEqual(server.pending_commands, 0)
        async with client.get("/auth/logout") as response:
            self.assertEqual(response.status, 405)
            self.assertEqual(response.headers["Allow"], "POST")
        await request("/auth/logout", method="POST")
        self.assertFalse(auth.session_db)
        self.assertIn("ERROR", await request("/cmd", method="POST", status=401,
                                             node=1235, cmd="core show version"))
