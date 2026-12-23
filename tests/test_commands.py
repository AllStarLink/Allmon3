import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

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
        self.session_id = self.auth.create_session("127.0.0.1", "operator")
        self.config = SimpleNamespace(
            host="localhost", port=5038, user="allmon", password="key", cmdport=8011
        )
        nodes = SimpleNamespace(nodes={1000: self.config}, colo_nodes={1001: 1000})
        self.server = ServerWS(None, nodes, self.auth)
        self.request = SimpleNamespace(
            post=AsyncMock(return_value={"cmd": "rpt nodes", "node": "1001"})
        )
        session = patch(
            "asl_allmon.allmon3_server.get_session", return_value={"auth_sess": self.session_id}
        )
        session.start()
        self.addCleanup(session.stop)

    async def call_cmd(self):
        response = await self.server._ServerWS__proc_cmd(self.request)
        self.assertEqual(response.status, 200)
        self.assertEqual(self.server.pending_commands, 0)
        return json.loads(response.text)

    async def test_one_message_and_close(self):
        socket = AsyncMock()
        socket.recv.return_value = "T0s="
        with patch(
            "asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket
        ) as connect:
            self.assertEqual(await self.call_cmd(), {"SUCCESS": "T0s="})
        self.assertEqual(connect.call_args.args[0], "ws://localhost:8011")
        socket.recv.assert_awaited_once()
        socket.close.assert_awaited_once()

    async def test_node_error(self):
        socket = AsyncMock()
        socket.recv.return_value = 'ERR: Asterisk rejected "command"'
        with patch("asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket):
            self.assertEqual(await self.call_cmd(), {"ERROR": 'Asterisk rejected "command"'})

    async def test_encoded_asterisk_error(self):
        socket = AsyncMock()
        socket.recv.return_value = base64.b64encode(b"ERR: Asterisk failed").decode("ASCII")
        with patch("asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket):
            self.assertEqual(await self.call_cmd(), {"ERROR": "Asterisk failed"})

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
        self.request.post.side_effect = stall
        with patch("asl_allmon.allmon3_server.connect") as connect:
            self.assertEqual(await self.call_cmd(), {"ERROR": "Command timed out"})
        connect.assert_not_called()

    async def test_command_reply_timeout_aborts_connection(self):
        self.server.COMMAND_TIMEOUT = 0.01
        socket = AsyncMock(transport=Mock())
        socket.recv.side_effect = stall
        with patch("asl_allmon.allmon3_server.connect", new_callable=AsyncMock, return_value=socket):
            self.assertEqual(await self.call_cmd(), {"ERROR": "Command timed out"})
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
            self.assertEqual(await self.call_cmd(), {"ERROR": "user not authorized"})
        connect.assert_not_called()
        self.assertNotIn(self.session_id, self.auth.session_db)

    async def test_logout_destroys_server_session(self):
        cookie = Mock()
        cookie.get.return_value = self.session_id
        request = SimpleNamespace(url=SimpleNamespace(path="/auth/logout"))
        with patch("asl_allmon.allmon3_server.get_session", return_value=cookie):
            response = await self.server._ServerWS__proc_auth(request)
        self.assertEqual(json.loads(response.text), {"SECURITY": "No Session"})
        cookie.invalidate.assert_called_once()
        self.assertNotIn(self.session_id, self.auth.session_db)

    def test_session_refresh_and_cleanup(self):
        with patch("asl_allmon.security.time.monotonic", return_value=100):
            session_id = self.auth.create_session("127.0.0.1", "operator")
        with patch("asl_allmon.security.time.monotonic", return_value=100 + 15 * 60):
            self.assertIsNotNone(self.auth.refresh_session(session_id))
        with patch("asl_allmon.security.time.monotonic", return_value=100 + 65 * 60):
            self.assertEqual(self.auth.expire_sessions(), 0)
        with patch("asl_allmon.security.time.monotonic", return_value=100 + 75 * 60):
            self.assertEqual(self.auth.expire_sessions(), 1)
        self.assertNotIn(session_id, self.auth.session_db)

    def test_failed_reload_keeps_credentials_restrictions_and_sessions(self):
        restrictions = self.auth.user_restrictions
        restrictions.write_text("operator|1000\n")
        self.auth.reload_db()
        session_id = self.auth.create_session("127.0.0.1", "operator")
        self.auth.user_file.write_text("user|pass\nnew|placeholder\n")
        restrictions.unlink()

        with self.assertRaises(FileNotFoundError):
            self.auth.reload_db()
        self.assertEqual(self.auth.userdb, {"operator": "placeholder"})
        self.assertEqual(self.auth.restricted_users, ["operator"])
        self.assertEqual(self.auth.restrictdb, ["operator1000"])
        self.assertIsNotNone(self.auth.refresh_session(session_id))

        restrictions.write_text("new|1001\n")
        self.auth.reload_db()
        self.assertEqual(self.auth.userdb, {"new": "placeholder"})
        self.assertEqual(self.auth.restricted_users, ["new"])
        self.assertEqual(self.auth.restrictdb, ["new1001"])
        self.assertIsNone(self.auth.refresh_session(session_id))

    async def test_node_closes_ami_after_failed_connect(self):
        node = NodeCmdWS(1000, self.config, None)
        socket = AsyncMock()
        socket.recv.return_value = "encoded command"
        ami = AsyncMock()
        ami.asl_create_connection.return_value = False
        with patch("asl_allmon.allmon3_ws_cmd.ami_parser.decrypt_msg", return_value="rpt nodes"):
            with patch("asl_allmon.allmon3_ws_cmd.ami_conn.AMI", return_value=ami):
                await node.handler(socket)
        socket.send.assert_awaited_once_with("ERR: Asterisk command service unavailable")
        ami.close.assert_awaited_once()

    async def test_node_base64_encodes_parser_errors(self):
        node = NodeCmdWS(1000, self.config, None)
        socket = AsyncMock()
        socket.recv.return_value = "encoded command"
        ami = AsyncMock()
        parser = AsyncMock()
        parser.asl_cmd.return_value = "ERR: Asterisk failed"
        with patch("asl_allmon.allmon3_ws_cmd.ami_parser.decrypt_msg", return_value="rpt nodes"):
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
