import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiohttp.test_utils import make_mocked_request

from asl_allmon.allmon3_server import ServerWS
from asl_allmon.allmon3_ws_cmd import NodeCmdWS
from asl_allmon.security import Security


async def stall(*args):
    await asyncio.Future()


class CommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        users = Path(directory.name, "users")
        users.write_text("user|pass\noperator|placeholder\n")
        restrictions = Path(directory.name, "restrictions")
        restrictions.touch()
        self.auth = Security(users, restrictions)
        self.session = self.auth.create_session(
            "operator", "local", False, self.auth.fingerprint("local", "operator")
        )
        self.session_id = self.session.session_id
        self.config = SimpleNamespace(
            host="localhost", port=5038, user="allmon", password="key", cmdport=8011, command_token="backend-test-key"
        )
        nodes = SimpleNamespace(nodes={1000: self.config}, colo_nodes={1001: 1000})
        self.server = ServerWS(None, nodes, self.auth)
        self.request = make_mocked_request("POST", "/cmd", headers={
            "Origin": "http://localhost", "X-CSRF-Token": self.session.csrf,
            "Cookie": f"allmon3_session_http={self.session_id}; allmon3_csrf_http={self.session.csrf}",
        })
        context = patch("asl_allmon.auth_http.transport.request_context",
                        return_value=(False, "http://localhost", "127.0.0.1", "/"))
        context.start()
        self.addCleanup(context.stop)
        form = patch("asl_allmon.allmon3_server.scalar_form", new_callable=AsyncMock,
                     return_value={"cmd": "rpt nodes", "node": "1001"})
        self.form = form.start()
        self.addCleanup(form.stop)

    async def call_cmd(self, status=200):
        response = await self.server._ServerWS__proc_cmd(self.request)
        self.assertEqual(response.status, status)
        self.assertEqual(self.server.pending_commands, 0)
        return json.loads(response.text)

    async def test_restricted_command_targets(self):
        self.auth.restrictions = {"operator": {1001}}
        for command in ("rpt cmd 1000 cop 2 xxx", "database deltree allowlist/1000",
                        "database deltree allowlist", "radio key", "rpt unknown 1001"):
            self.form.return_value = {"node": "1001", "cmd": command}
            with patch("asl_allmon.allmon3_server.connect") as connect:
                await self.call_cmd(403)
                connect.assert_not_called()
        for command in ("rpt cmd 1001 ilink 3 2000", "rpt stats 1001",
                        "database put allowlist/1001 2000 reason"):
            self.assertTrue(self.server.command_allowed("operator", 1001, command))

    async def test_command_admission_and_release(self):
        self.server.MAX_PENDING_COMMANDS = 0
        await self.call_cmd(429)
        self.server.MAX_PENDING_COMMANDS = 32
        for counts, key in ((self.server.command_users, "operator"),
                            (self.server.command_nodes, 1000)):
            counts[key] = 4
            with patch("asl_allmon.allmon3_server.connect") as connect:
                await self.call_cmd(429)
                connect.assert_not_called()
            counts.clear()
        with patch("asl_allmon.allmon3_server.connect", side_effect=OSError):
            await self.call_cmd(503)
        self.assertEqual(self.server.command_users, {})
        self.assertEqual(self.server.command_nodes, {})

    async def test_anonymous_slow_bodies_do_not_take_capacity(self):
        from dataclasses import replace
        context = self.server.auth.context(self.request, mutate=True)
        with patch.object(self.server.auth, "context", return_value=replace(context, session=None)):
            self.form.side_effect = stall
            responses = await asyncio.wait_for(asyncio.gather(*(
                self.server._ServerWS__proc_cmd(self.request) for _ in range(40)
            )), 1)
        self.assertTrue(all(response.status == 401 for response in responses))
        self.form.assert_not_awaited()
        self.assertEqual(self.server.pending_commands, 0)
        self.form.side_effect = None
        await self.test_one_message_and_close()

    async def test_concurrent_http_saturation_and_disconnect(self):
        entered = asyncio.Event()
        async def blocked_form(request):
            entered.set()
            await asyncio.Future()
        self.form.side_effect = blocked_form
        self.server.MAX_PENDING_COMMANDS = 2
        tasks = [asyncio.create_task(self.server._ServerWS__proc_cmd(self.request)) for _ in range(2)]
        try:
            await asyncio.wait_for(entered.wait(), 1)
            await asyncio.sleep(0)
            self.assertEqual(self.server.pending_commands, 2)
            response = await self.server._ServerWS__proc_cmd(self.request)
            self.assertEqual(response.status, 429)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(self.server.pending_commands, 0)
        self.form.side_effect = None
        await self.test_one_message_and_close()

    async def test_backend_disconnect_keeps_capacity_until_completion(self):
        from websockets.legacy.server import serve
        from websockets.legacy.client import connect
        node = NodeCmdWS(1000, self.config, None)
        node.MAX_ACTIVE = 1
        entered, release = asyncio.Event(), asyncio.Event()
        async def command(message):
            entered.set()
            await release.wait()
            return "T0s="
        with patch.object(node, "_NodeCmdWS__run_command", side_effect=command):
            async with serve(node.handler, "127.0.0.1", 0) as listener:
                url = f"ws://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
                try:
                    async with connect(url) as client:
                        await client.send("rpt stats 1000")
                        await asyncio.wait_for(entered.wait(), 1)
                    # The real socket has disconnected while backend work remains.
                    self.assertEqual(node.active, 1)
                    async def rejected():
                        async with connect(url) as client:
                            self.assertEqual(await client.recv(), "ERR: Command capacity exhausted")
                    await asyncio.gather(*(rejected() for _ in range(8)))
                    self.assertEqual(node.active, 1)
                finally:
                    release.set()
                async with asyncio.timeout(2):
                    while node.active:
                        await asyncio.sleep(0.01)
                async with connect(url) as client:
                    await client.send("rpt stats 1000")
                    self.assertEqual(await client.recv(), "T0s=")
        self.assertEqual(NodeCmdWS.active_global, 0)

    async def test_one_message_and_close(self):
        socket = AsyncMock()
        socket.recv.return_value = "T0s="
        with patch(
            "asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket
        ) as connect:
            self.assertEqual(await self.call_cmd(), {"SUCCESS": "T0s="})
        self.assertEqual(connect.call_args.args[0], "ws://127.0.0.1:8011")
        self.assertEqual(connect.call_args.kwargs["extra_headers"], {"Authorization": "Bearer backend-test-key"})
        socket.send.assert_awaited_once_with("rpt nodes")
        socket.recv.assert_awaited_once()
        socket.close.assert_awaited_once()

    async def test_node_error(self):
        socket = AsyncMock()
        socket.recv.return_value = 'ERR: Asterisk rejected "command"'
        with patch("asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket):
            self.assertEqual(await self.call_cmd(502), {"ERROR": 'Asterisk rejected "command"', "code": "command_failed"})

    async def test_encoded_asterisk_error(self):
        socket = AsyncMock()
        socket.recv.return_value = base64.b64encode(b"ERR: Asterisk failed").decode("ASCII")
        with patch("asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket):
            self.assertEqual(await self.call_cmd(502), {"ERROR": "Asterisk failed", "code": "command_failed"})

    async def test_response_flush_timeout_aborts_transport(self):
        self.server.HTTP_FLUSH_TIMEOUT = 0.01
        request = SimpleNamespace(path="/cmd", transport=Mock())
        response = AsyncMock()
        response.write_eof.side_effect = stall
        handler = AsyncMock(return_value=response)
        returned = await self.server._ServerWS__flush_response(request, handler)
        self.assertIs(returned, response)
        response.prepare.assert_awaited_once_with(request)
        request.transport.abort.assert_called_once()

    async def test_slow_request_body(self):
        self.server.COMMAND_TIMEOUT = 0.01
        self.form.side_effect = stall
        with patch("asl_allmon.allmon3_server.connect") as connect:
            self.assertEqual(await self.call_cmd(503), {"ERROR": "Command timed out", "code": "unavailable"})
        connect.assert_not_called()

    async def test_command_reply_timeout_aborts_connection(self):
        self.server.COMMAND_TIMEOUT = 0.01
        socket = AsyncMock(transport=Mock())
        socket.recv.side_effect = stall
        with patch("asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket):
            self.assertEqual(await self.call_cmd(503), {"ERROR": "Command timed out", "code": "outcome_unknown"})
        socket.transport.abort.assert_called_once()

    async def test_slow_close_keeps_successful_reply(self):
        self.server.WS_CLOSE_TIMEOUT = 0.01
        socket = AsyncMock(transport=Mock())
        socket.recv.return_value = "T0s="
        socket.close.side_effect = stall
        with patch("asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket):
            self.assertEqual(await self.call_cmd(), {"SUCCESS": "T0s="})
        socket.transport.abort.assert_called_once()

    async def test_expired_session_is_denied(self):
        self.auth.session_db[self.session_id].last_activity -= self.auth.SESSION_IDLE_TIMEOUT
        with patch("asl_allmon.allmon3_server.connect") as connect:
            self.assertEqual((await self.call_cmd(401))["code"], "session_expired")
        connect.assert_not_called()
        self.assertNotIn(self.session_id, self.auth.session_db)

    def test_session_check_and_cleanup(self):
        self.auth.destroy_session(self.session_id)
        with patch("asl_allmon.security.time.monotonic", return_value=100):
            session = self.auth.create_session("operator", "local", False, "hash")
        with patch("asl_allmon.security.time.monotonic", return_value=100 + 15 * 60):
            self.assertIsNotNone(self.auth.get_session(session.session_id, False))
        with patch("asl_allmon.security.time.monotonic", return_value=100 + 30 * 60):
            self.assertEqual(self.auth.expire_sessions(), 1)
        self.assertNotIn(session.session_id, self.auth.session_db)

    def test_failed_reload_keeps_credentials_restrictions_and_sessions(self):
        restrictions = self.auth.user_restrictions
        restrictions.write_text("operator|1000\n")
        self.auth.reload_db()
        session_id = self.auth.create_session("operator", "local", False, "hash").session_id
        self.auth.user_file.write_text("user|pass\nnew|placeholder\n")
        restrictions.unlink()

        with self.assertRaises(FileNotFoundError):
            self.auth.reload_db()
        self.assertEqual(self.auth.userdb, {"operator": "placeholder"})
        self.assertEqual(self.auth.restrictions, {"operator": {1000}})
        self.assertIsNotNone(self.auth.get_session(session_id, False))

        restrictions.write_text("new|1001\n")
        self.auth.reload_db()
        self.assertEqual(self.auth.userdb, {"new": "placeholder"})
        self.assertEqual(self.auth.restrictions, {"new": {1001}})
        self.assertIsNone(self.auth.get_session(session_id, False))

    async def test_node_closes_ami_after_failed_connect(self):
        node = NodeCmdWS(1000, self.config, None)
        socket = AsyncMock()
        socket.recv.return_value = "rpt nodes"
        ami = AsyncMock()
        ami.asl_create_connection.return_value = False
        with patch("asl_allmon.allmon3_ws_cmd.ami_conn.AMI", return_value=ami):
            await node.handler(socket)
        socket.send.assert_awaited_once_with("ERR: Asterisk command service unavailable")
        ami.close.assert_awaited_once()

    async def test_node_base64_encodes_parser_errors(self):
        node = NodeCmdWS(1000, self.config, None)
        socket = AsyncMock()
        socket.recv.return_value = "rpt nodes"
        ami = AsyncMock()
        parser = AsyncMock()
        parser.asl_cmd.return_value = "ERR: Asterisk failed"
        with patch("asl_allmon.allmon3_ws_cmd.ami_conn.AMI", return_value=ami):
            with patch("asl_allmon.allmon3_ws_cmd.ami_parser.AMIParser", return_value=parser):
                await node.handler(socket)
        socket.send.assert_awaited_once_with(
            base64.b64encode(b"ERR: Asterisk failed").decode("ASCII")
        )
        ami.close.assert_awaited_once()

    async def test_node_command_receive_timeout(self):
        node = NodeCmdWS(1000, self.config, None)
        node.RECEIVE_TIMEOUT = 0.01
        socket = AsyncMock()
        socket.recv.side_effect = stall
        await node.handler(socket)
        socket.send.assert_awaited_once_with("ERR: Timed out waiting for a command")

    async def test_node_stops_sending_to_a_stalled_peer(self):
        node = NodeCmdWS(1000, self.config, None)
        node.SEND_TIMEOUT = 0.01
        socket = AsyncMock(transport=Mock())
        socket.recv.return_value = b"not a text command"
        socket.send.side_effect = stall
        await node.handler(socket)
        socket.transport.abort.assert_called_once()


if __name__ == "__main__":
    unittest.main()
