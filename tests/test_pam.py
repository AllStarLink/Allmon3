import asyncio
import io
import json
import socket
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asl_allmon import pam_helper
from asl_allmon.pam_client import PamClient, PamUnavailable


def frames(*messages):
    return io.BytesIO(b"".join(json.dumps(message).encode() + b"\n" for message in messages))


class PamHelperTests(unittest.TestCase):
    def test_nss_primary_supplementary_and_root(self):
        for uid, primary, groups, expected in [
            (1000, 20, [20], True),
            (1000, 21, [21, 20], True),
            (1000, 21, [21], False),
            (0, 20, [20], False),
        ]:
            with self.subTest(uid=uid, primary=primary, groups=groups):
                account = SimpleNamespace(pw_name="operator", pw_uid=uid, pw_gid=primary)
                with (
                    patch.object(pam_helper.pwd, "getpwnam", return_value=account),
                    patch.object(pam_helper.grp, "getgrnam", return_value=SimpleNamespace(gr_gid=20)),
                    patch.object(pam_helper.os, "getgrouplist", return_value=groups),
                ):
                    self.assertEqual(pam_helper._eligible("operator"), expected)

    def test_pam_peer_checks_account_uid(self):
        connection = Mock()
        for uid in (0, 20, 21):
            connection.getsockopt.return_value = struct.pack("3i", 1000, uid, 20)
            with patch.object(pam_helper.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=20)):
                self.assertEqual(pam_helper._verified_peer(connection), uid == 20)

    def test_login_uses_password_then_challenges_and_rechecks_group(self):
        reader = frames(
            {"op": "login", "user": "operator", "remote_addr": "127.0.0.1", "password": "starter"},
            {"answer": "123456"},
        )
        writer = io.BytesIO()

        def authenticate(user, remote_addr, login, respond):
            self.assertEqual((user, remote_addr, login), ("operator", "127.0.0.1", True))
            self.assertEqual(respond("Password", False), "starter")
            self.assertEqual(respond("One-time code", False), "123456")
            return pam_helper.PAM_SUCCESS

        with (
            patch.object(pam_helper, "_eligible", side_effect=[True, False]) as eligible,
            patch.object(pam_helper, "_pam", side_effect=authenticate),
        ):
            self.assertEqual(pam_helper._serve(reader, writer), "denied")
        self.assertEqual(eligible.call_count, 2)
        self.assertEqual(json.loads(writer.getvalue()), {
            "status": "prompt", "prompt": "One-time code", "echo": False,
        })

    def test_sixth_prompt_is_denied(self):
        reader = frames(
            {"op": "login", "user": "operator", "remote_addr": "", "password": "starter"},
            *({"answer": "answer"} for _ in range(4)),
        )
        writer = io.BytesIO()

        def authenticate(user, remote_addr, login, respond):
            for _ in range(5):
                respond("Prompt", False)
            with self.assertRaises(pam_helper._Rejected):
                respond("Prompt", False)
            return pam_helper.PAM_CONV_ERR

        with (
            patch.object(pam_helper, "_eligible", return_value=True),
            patch.object(pam_helper, "_pam", side_effect=authenticate),
        ):
            self.assertEqual(pam_helper._serve(reader, writer), "denied")
        self.assertEqual(len(writer.getvalue().splitlines()), 4)

    def test_check_runs_account_only_and_cannot_answer_prompts(self):
        reader = frames({"op": "check", "user": "operator", "remote_addr": ""})
        writer = io.BytesIO()

        def account(user, remote_addr, login, respond):
            self.assertFalse(login)
            with self.assertRaises(pam_helper._Rejected):
                respond("Password", False)
            return pam_helper.PAM_CONV_ERR

        with (
            patch.object(pam_helper, "_eligible", return_value=True),
            patch.object(pam_helper, "_pam", side_effect=account),
        ):
            self.assertEqual(pam_helper._serve(reader, writer), "denied")
        self.assertEqual(writer.getvalue(), b"")


class PamClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name, "pam.sock")

    async def test_missing_helper(self):
        with self.assertRaises(PamUnavailable):
            await PamClient(self.path).check("operator")

    async def test_root_peer_required(self):
        peer_uid = 42
        writer = Mock()
        peer = writer.get_extra_info.return_value
        peer.getsockopt.return_value = struct.pack("3i", 1000, peer_uid, 0)
        with patch.object(asyncio, "open_unix_connection", return_value=(None, writer)):
            with self.assertRaises(PamUnavailable):
                await PamClient(self.path).start("operator", "password", "")
        peer.getsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        writer.close.assert_called_once()

    async def test_mfa_round_trip_and_single_use(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b'{"status":"prompt","prompt":"Code","echo":false}\n')
        writer = Mock(drain=AsyncMock())
        peer = writer.get_extra_info.return_value
        peer.getsockopt.return_value = struct.pack("3i", 1000, 0, 0)

        with patch.object(asyncio, "open_unix_connection", return_value=(reader, writer)):
            challenge = await PamClient(self.path).start("operator", "starter", "")
        self.assertEqual(json.loads(writer.write.call_args.args[0])["password"], "starter")
        self.assertEqual(challenge.prompt, "Code")
        self.assertFalse(challenge.echo)
        reader.feed_data(b'{"status":"ok"}\n')
        self.assertTrue(await challenge.answer("123456"))
        self.assertEqual(json.loads(writer.write.call_args.args[0]), {"answer": "123456"})
        writer.close.assert_called_once()
        self.assertFalse(await challenge.answer("123456"))

    async def test_cancel_closes_helper_connection(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b'{"status":"prompt","prompt":"Code","echo":false}\n')
        writer = Mock(drain=AsyncMock())
        peer = writer.get_extra_info.return_value
        peer.getsockopt.return_value = struct.pack("3i", 1000, 0, 0)

        with patch.object(asyncio, "open_unix_connection", return_value=(reader, writer)):
            challenge = await PamClient(self.path).start("operator", "starter", "")
        await challenge.close()
        writer.close.assert_called_once()
        self.assertFalse(await challenge.answer("123456"))
