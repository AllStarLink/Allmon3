import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from asl_allmon import ami_conn


class AMITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.reader = asyncio.StreamReader()
        self.writer = Mock()
        self.writer.drain = AsyncMock()
        self.writer.wait_closed = AsyncMock()
        self.ami = ami_conn.AMI("example.invalid", 5038, "my-user", "my-secret")
        self.connect = AsyncMock(return_value=(self.reader, self.writer))
        patcher = patch.object(asyncio, "open_connection", self.connect)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def login(self):
        self.reader.feed_data(
            b"Asterisk Call Manager/7.0.0\r\n"
            b"Response: Success\r\nMessage: Authentication accepted\r\n\r\n"
        )
        self.assertTrue(await self.ami.asl_create_connection())

    def assert_aborted(self):
        self.assertIsNone(self.ami.ami_reader)
        self.assertIsNone(self.ami.ami_writer)
        self.writer.transport.abort.assert_called_once()

    async def test_fragmented_banner_and_response(self):
        async def feed():
            for chunk in (
                b"Aster", b"isk Call Manager/7.0.0\r", b"\n",
                b"Response: Success\r\nMessage: Authenticated\r\n\r", b"\n",
            ):
                self.reader.feed_data(chunk)
                await asyncio.sleep(0)

        feeder = asyncio.create_task(feed())
        self.assertTrue(await self.ami.asl_create_connection())
        await feeder

        async def feed_output():
            for chunk in (
                b"Response: Success\r\nOutput: caf\xc3", b"\xa9\r\n\r", b"\n",
            ):
                self.reader.feed_data(chunk)
                await asyncio.sleep(0)

        feeder = asyncio.create_task(feed_output())
        self.assertEqual(
            await self.ami.asl_cmd_response("ACTION: COMMAND\r\n"),
            "Response: Success\r\nOutput: café\r\n\r\n",
        )
        await feeder

    async def test_classic_response_with_blank_lines_and_read_ahead(self):
        await self.login()
        classic = (
            b"Response: Follows\r\nPrivilege: Command\r\n"
            b"line 1\r\n\r\nline 3\r\n--END COMMAND--\r\n\r\n"
        )
        another = b"Response: Success\r\n\r\n"
        self.reader.feed_data(classic + another)
        self.assertEqual(
            await self.ami.asl_cmd_response("ACTION: COMMAND\r\n"), classic.decode()
        )
        self.assertEqual(
            await self.ami.asl_cmd_response("ACTION: COMMAND\r\n"), another.decode()
        )

    async def test_connection_deadline_covers_login(self):
        self.reader.feed_data(b"Asterisk Call Manager/7.0.0\r\n")
        with patch.object(ami_conn, "_CONNECT_TIMEOUT", 0.01):
            with self.assertLogs(ami_conn.log, level="WARNING") as logs:
                with self.assertRaisesRegex(ami_conn.AMIException, "connection timed out"):
                    await self.ami.asl_create_connection()
        self.writer.drain.assert_awaited_once()
        self.assert_aborted()
        self.assertNotIn("my-user", "\n".join(logs.output))
        self.assertNotIn("my-secret", "\n".join(logs.output))

    async def test_rejected_login_omits_peer_message(self):
        self.reader.feed_data(
            b"Asterisk Call Manager/7.0.0\r\n"
            b"Response: Error\r\nMessage: my-user my-secret\r\n\r\n"
        )
        with self.assertLogs(ami_conn.log, level="DEBUG") as logs:
            with self.assertRaisesRegex(ami_conn.AMIException, "^AMI login rejected$"):
                await self.ami.asl_create_connection()
        self.assert_aborted()
        self.assertNotIn("my-user", "\n".join(logs.output))
        self.assertNotIn("my-secret", "\n".join(logs.output))

    async def test_command_deadline_covers_drain(self):
        await self.login()

        async def stalled_drain():
            await asyncio.Future()

        self.writer.drain.side_effect = stalled_drain
        with patch.object(ami_conn, "_COMMAND_TIMEOUT", 0.01):
            with self.assertLogs(ami_conn.log, level="WARNING"):
                with self.assertRaisesRegex(ami_conn.AMIException, "command timed out"):
                    await self.ami.asl_cmd_response("ACTION: COMMAND\r\n")
        self.assert_aborted()

    async def test_command_read_timeout_leaves_connection_reusable(self):
        await self.login()
        self.reader.feed_data(b"Response: Success\r\n")
        with patch.object(ami_conn, "_COMMAND_TIMEOUT", 0.01):
            with self.assertLogs(ami_conn.log, level="WARNING"):
                with self.assertRaisesRegex(ami_conn.AMIException, "command timed out"):
                    await self.ami.asl_cmd_response("ACTION: COMMAND\r\n")
        self.assert_aborted()

        self.reader = asyncio.StreamReader()
        self.writer = Mock()
        self.writer.drain = AsyncMock()
        self.connect.return_value = self.reader, self.writer
        await self.login()
        self.reader.feed_data(b"Response: Success\r\n\r\n")
        self.assertEqual(
            await self.ami.asl_cmd_response("ACTION: COMMAND\r\n"),
            "Response: Success\r\n\r\n",
        )

    async def test_response_size_limit(self):
        await self.login()
        response = b"Response: Success\r\nOutput: large\r\n\r\n"
        with patch.object(ami_conn, "_MAX_RESPONSE_BYTES", len(response)):
            self.reader.feed_data(response)
            self.assertEqual(
                await self.ami.asl_cmd_response("ACTION: COMMAND\r\n"),
                response.decode(),
            )
            self.reader.feed_data(response.replace(b"large", b"larger"))
            with self.assertLogs(ami_conn.log, level="WARNING"):
                with self.assertRaisesRegex(ami_conn.AMIException, "size limit exceeded"):
                    await self.ami.asl_cmd_response("ACTION: COMMAND\r\n")
        self.assert_aborted()

    async def test_eof_mid_response(self):
        await self.login()
        self.reader.feed_data(b"Response: Success\r\n")
        self.reader.feed_eof()
        with self.assertLogs(ami_conn.log, level="WARNING"):
            with self.assertRaisesRegex(ami_conn.AMIException, "closed before the end"):
                await self.ami.asl_cmd_response("ACTION: COMMAND\r\n")
        self.assert_aborted()

    async def test_command_cancellation_aborts(self):
        await self.login()
        command = asyncio.create_task(self.ami.asl_cmd_response("ACTION: COMMAND\r\n"))
        await asyncio.sleep(0)
        command.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await command
        self.assert_aborted()

    async def test_close_aborts_if_shutdown_stalls(self):
        await self.login()

        async def stalled_close():
            await asyncio.Future()

        self.writer.wait_closed.side_effect = stalled_close
        with patch.object(ami_conn, "_CLOSE_TIMEOUT", 0.01):
            with self.assertLogs(ami_conn.log, level="WARNING"):
                await self.ami.close()
        self.writer.close.assert_called_once()
        self.assert_aborted()


if __name__ == "__main__":
    unittest.main()
