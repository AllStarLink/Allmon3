import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asl_allmon import allmon3_ws_status, allmon3_ws_voter, ami_conn, ws_broadcaster


class FakeWebSocket:
    def __init__(self, name, *, stall_send=False, stall_close=False):
        self.remote_address = name
        self.close_code = 1000
        self.close_reason = ""
        self.transport = Mock()
        self.closed = asyncio.Event()
        self.transport.abort.side_effect = self.closed.set
        self.send_started = asyncio.Event()
        self.sent = asyncio.Queue()
        self.stall_send = stall_send
        self.stall_close = stall_close

    async def wait_closed(self):
        await self.closed.wait()

    async def send(self, message):
        self.send_started.set()
        if self.stall_send:
            await asyncio.Future()
        self.sent.put_nowait(message)

    async def close(self):
        if self.stall_close:
            await asyncio.Future()
        self.closed.set()


class BroadcasterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.broadcaster = ws_broadcaster.WebsocketBroadcaster()
        self.connections = set()

    async def start_handler(self, websocket):
        task = asyncio.create_task(self.broadcaster.handler(websocket, self.connections, "test node 1000"))
        await asyncio.sleep(0)
        self.assertIn(websocket, self.connections)
        self.addAsyncCleanup(self.stop_handler, task)
        return task

    async def stop_handler(self, task):
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_coalesces_by_node_without_delaying_fast_reader(self):
        with self.broadcaster.subscribe() as fast, self.broadcaster.subscribe() as slow:
            for version in range(100):
                self.broadcaster.publish(f"A:{version}", key=1000)
                self.broadcaster.publish(f"B:{version}", key=2000)
                self.assertEqual(await fast.receive(), f"A:{version}")
                self.assertEqual(await fast.receive(), f"B:{version}")
            self.assertEqual(len(slow.pending), 2)
            self.assertEqual(slow.dropped, 198)
            self.assertEqual(await slow.receive(), "A:99")
            self.assertEqual(await slow.receive(), "B:99")

    async def test_voter_retains_one_pending_snapshot(self):
        with self.broadcaster.subscribe() as subscriber:
            for version in range(100):
                self.broadcaster.publish(str(version))
            self.assertEqual(len(subscriber.pending), 1)
            self.assertEqual(await subscriber.receive(), "99")

    async def test_error_discards_stale_state_and_precedes_recovery(self):
        with self.broadcaster.subscribe() as subscriber:
            self.broadcaster.publish("stale A", key=1000)
            self.broadcaster.publish("stale B", key=2000)
            self.broadcaster.publish_error("AMI unavailable")
            with self.broadcaster.subscribe() as joined_during_outage:
                self.assertEqual(await joined_during_outage.receive(), "AMI unavailable")
            self.broadcaster.publish("recovered B", key=2000)
            self.assertEqual(await subscriber.receive(), "AMI unavailable")
            self.assertEqual(await subscriber.receive(), "recovered B")
            self.assertFalse(subscriber.pending)
            with self.broadcaster.subscribe() as joined_after_recovery:
                self.assertIsNone(joined_after_recovery.error)

    async def test_idle_disconnect_and_cancellation_leave_other_subscribers(self):
        first = FakeWebSocket("first")
        second = FakeWebSocket("second")
        third = FakeWebSocket("third")
        first_task = await self.start_handler(first)
        second_task = await self.start_handler(second)
        await self.start_handler(third)

        first.closed.set()
        await asyncio.wait_for(first_task, 1)
        second_task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await second_task

        self.assertEqual(self.connections, {third})
        self.assertEqual(len(self.broadcaster.subscribers), 1)
        self.broadcaster.publish("still working")
        self.assertEqual(await asyncio.wait_for(third.sent.get(), 1), "still working")

    async def test_stalled_send_is_evicted(self):
        slow = FakeWebSocket("slow", stall_send=True)
        fast = FakeWebSocket("fast")
        with (
            patch.object(ws_broadcaster, "SEND_TIMEOUT", 0.03),
            self.assertLogs(ws_broadcaster.__name__, "WARNING") as logs,
        ):
            slow_task = await self.start_handler(slow)
            await self.start_handler(fast)
            self.broadcaster.publish("first")
            await asyncio.wait_for(slow.send_started.wait(), 1)
            self.assertEqual(await asyncio.wait_for(fast.sent.get(), 1), "first")
            self.broadcaster.publish("second")
            self.assertEqual(await asyncio.wait_for(fast.sent.get(), 1), "second")
            await asyncio.wait_for(slow_task, 1)

        self.assertEqual(self.connections, {fast})
        self.assertEqual(len(self.broadcaster.subscribers), 1)
        self.assertIn("test node 1000 WebSocket send to slow", logs.output[0])
        slow.transport.abort.assert_called_once()


    async def test_stalled_close_is_bounded(self):
        websocket = FakeWebSocket("slow close", stall_close=True)
        with (
            patch.object(ws_broadcaster, "CLOSE_TIMEOUT", 0.03),
            self.assertLogs(ws_broadcaster.__name__, "WARNING") as logs,
        ):
            task = await self.start_handler(websocket)
            websocket.closed.set()
            await asyncio.wait_for(task, 1)

        self.assertFalse(self.connections)
        self.assertFalse(self.broadcaster.subscribers)
        self.assertIn("test node 1000 WebSocket close for slow close", logs.output[0])
        websocket.transport.abort.assert_called_once()


class StreamTests(unittest.IsolatedAsyncioTestCase):
    def make_streams(self):
        config = SimpleNamespace(
            node=1000, host="test", port=5038, user="user", password="secret",
            monport=1234, voterports={1000: 1235}, retrycount=2, retryinterval=0,
            pollinterval=0, vpollinterval=0, node_mon_list={1000: {"ME": 1000}},
        )
        web_config = SimpleNamespace(ws_bind_addr="127.0.0.1")
        database = SimpleNamespace(node_database={})
        return (
            (allmon3_ws_status, allmon3_ws_status.NodeStatusWS(1000, config, database, web_config)),
            (allmon3_ws_voter, allmon3_ws_voter.NodeVoterWS(1000, config, web_config)),
        )

    async def test_startup_serves_outage_before_ami_recovers(self):
        for module, stream in self.make_streams():
            with self.subTest(stream=type(stream).__name__):
                is_status = module is allmon3_ws_status
                stream.node_config.node_mon_list[2000] = {"ME": 2000}
                broadcaster = stream.bcast_ws if is_status else stream.voter_ws
                ami = AsyncMock()
                listener = AsyncMock()
                first_attempt = True

                async def connect():
                    nonlocal first_attempt
                    listener.__aenter__.assert_awaited_once()
                    if first_attempt:
                        first_attempt = False
                        return False
                    with broadcaster.subscribe() as subscriber:
                        message = await asyncio.wait_for(subscriber.receive(), 1)
                    if is_status:
                        self.assertEqual(json.loads(message), {
                            "1000": "ERROR", "2000": "ERROR",
                            "ERROR": "Allmon3 is trying to re-establish this connection...",
                        })
                    else:
                        self.assertIn(">Allmon3 is trying to reconnect...</div>", message)
                    return True

                ami.asl_create_connection.side_effect = connect
                with (
                    patch.object(module.ami_conn, "AMI", return_value=ami),
                    patch.object(module, "serve", return_value=listener) as serve,
                    patch.object(stream, "broadcast", new_callable=AsyncMock) as broadcast,
                    self.assertLogs(module.__name__, "WARNING"),
                ):
                    await stream.main()
                broadcast.assert_awaited_once()
                self.assertEqual(ami.asl_create_connection.await_count, 2)
                ami.close.assert_awaited_once()
                self.assertEqual(serve.call_args.kwargs["ping_interval"], 20)
                self.assertEqual(serve.call_args.kwargs["ping_timeout"], 20)

    async def test_finite_retry_count_exhausts_after_configured_attempts(self):
        for module, stream in self.make_streams():
            with self.subTest(stream=type(stream).__name__):
                stream.ami = AsyncMock()
                stream.ami.asl_create_connection.return_value = False
                parser = AsyncMock()
                parser.parse_xstat.side_effect = ami_conn.AMIException("offline")
                parser.parse_voter_data.side_effect = ami_conn.AMIException("offline")
                stream.connections.add(object())
                exception_type = getattr(module, f"{type(stream).__name__}Exception")
                with (
                    patch.object(module.ami_parser, "AMIParser", return_value=parser),
                    self.assertLogs(module.__name__, "WARNING"),
                    self.assertRaisesRegex(exception_type, "after 2 retries"),
                ):
                    await stream.broadcast()
                self.assertEqual(stream.ami.asl_create_connection.await_count, 2)

    async def test_reconnect_retries_false_and_resumes_delivery(self):
        for module, stream in self.make_streams():
            with self.subTest(stream=type(stream).__name__):
                stream.ami = AsyncMock()
                stream.ami.asl_create_connection.side_effect = [False, True]
                parser = AsyncMock()
                poll = parser.parse_xstat if module is allmon3_ws_status else parser.parse_voter_data
                poll.side_effect = [ami_conn.AMIException("offline"), "recovered"]
                is_status = module is allmon3_ws_status
                broadcaster = stream.bcast_ws if is_status else stream.voter_ws
                if is_status:
                    stream.node_config.node_mon_list[2000] = {"ME": 2000}
                    parser.parse_xstat.side_effect = [ami_conn.AMIException("offline"), None, None]
                stream.connections.add(object())
                with (
                    patch.object(module.ami_parser, "AMIParser", return_value=parser),
                    self.assertLogs(module.__name__, "WARNING"),
                    broadcaster.subscribe() as subscriber,
                ):
                    task = asyncio.create_task(stream.broadcast())
                    try:
                        error = await asyncio.wait_for(subscriber.receive(), 1)
                        recovery = await asyncio.wait_for(subscriber.receive(), 1)
                        if is_status:
                            colocated_recovery = await asyncio.wait_for(subscriber.receive(), 1)
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)

                self.assertEqual(stream.ami.asl_create_connection.await_count, 2)
                if is_status:
                    self.assertEqual(json.loads(error)["1000"], "ERROR")
                    self.assertEqual(json.loads(error)["2000"], "ERROR")
                    self.assertEqual(json.loads(recovery), {"1000": {"ME": 1000}})
                    self.assertEqual(json.loads(colocated_recovery), {"2000": {"ME": 2000}})
                else:
                    self.assertIn(">Allmon3 is trying to reconnect...</div>", error)
                    self.assertEqual(recovery, "recovered")


if __name__ == "__main__":
    unittest.main()
