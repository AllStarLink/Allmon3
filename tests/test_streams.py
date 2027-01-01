import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asl_allmon import allmon3_ws_status, allmon3_ws_voter, ami_conn, ami_parser, node_configs, ws_broadcaster


class VoterConfigTests(unittest.TestCase):
    def test_poll_interval_is_positive_and_finite(self):
        config = {"host": "test", "user": "user", "pass": "secret", "voters": "1999"}
        self.assertEqual(node_configs.AllmonNodeConfig(1999, config).vpollinterval, 1)
        self.assertEqual(node_configs.AllmonNodeConfig(1999, {**config, "vpollinterval": "0.25"}).vpollinterval, 0.25)
        for invalid in ("0", "-1", "inf", "nan"):
            with self.subTest(invalid=invalid), self.assertRaises(node_configs.ASLNodeConfigException):
                node_configs.AllmonNodeConfig(1999, {**config, "vpollinterval": invalid})


class VoterParserTests(unittest.IsolatedAsyncioTestCase):
    node = 1999
    fixture = json.loads(
        (Path(__file__).resolve().parents[1] / "modernization/fixtures/ami.json").read_text()
    )["voters"]

    async def parse(self, response):
        ami = AsyncMock()
        ami.asl_cmd_response.return_value = response
        snapshot = await ami_parser.AMIParser(ami).parse_voter_data(self.node)
        ami.asl_cmd_response.assert_awaited_once_with("ACTION: VoterStatus\r\nNODE: 1999\r\n")
        return snapshot

    def snapshot(self, state, clients=None):
        return {"version": 1, "node": self.node, "state": state, "clients": clients or []}

    @staticmethod
    def client(identity, label, rssi, *, voted=False, mix=False, inactive=False):
        return {"id": identity, "label": label, "rssi": rssi,
                "voted": voted, "mix": mix, "inactive": inactive}

    async def test_order_and_independent_flags(self):
        self.assertEqual(await self.parse(self.fixture["winner"]), self.snapshot("ok", [
            self.client("Hill", "Hill", 255, voted=True),
            self.client("Local Mix", "Local", 82, mix=True),
            self.client("East Inactive", "East", 0, inactive=True),
        ]))
        self.assertEqual(await self.parse(self.fixture["mix-only"]), self.snapshot("ok", [
            self.client("Site A Mix", "Site A", 151, mix=True),
        ]))
        both = "Response: Success\r\nNode: 1999\r\nVoted: Hill\r\nClient:  Hill mix Master ActiveMaster Inactive \r\n"
        self.assertEqual(await self.parse(both), self.snapshot("ok", [
            self.client("Hill mix Master ActiveMaster Inactive", "Hill Master ActiveMaster", None,
                        voted=True, mix=True, inactive=True),
        ]))

    async def test_exact_winner_precedes_bare_master_lookup(self):
        self.assertEqual(await self.parse(self.fixture["master"]), self.snapshot("ok", [
            self.client("Hill Master ActiveMaster", "Hill Master ActiveMaster", 200, voted=True),
        ]))
        response = self.fixture["master"] + "Client: Hill\r\nRSSI: 0\r\n"
        self.assertEqual(await self.parse(response), self.snapshot("ok", [
            self.client("Hill Master ActiveMaster", "Hill Master ActiveMaster", 200),
            self.client("Hill", "Hill", 0, voted=True),
        ]))
        unmatched = self.fixture["master"].replace("Voted: Hill", "Voted: Unknown")
        self.assertEqual(await self.parse(unmatched), self.snapshot("ok", [
            self.client("Hill Master ActiveMaster", "Hill Master ActiveMaster", 200),
        ]))

    async def test_readings_belong_to_one_client_block(self):
        response = (
            "Response: Success\r\nNode: 1999\r\nRSSI: 82\r\n"
            "Client: Missing\r\nClient: Valid\r\nRSSI: 254\r\n"
            "Client: Repeated\r\nRSSI: 1\r\nRSSI: 1\r\n"
            "Client: Too large\r\nRSSI: 256\r\nClient: Too small\r\nRSSI: -1\r\n"
            "Client: Malformed\r\nRSSI: unknown\r\n"
        )
        self.assertEqual(await self.parse(response), self.snapshot("ok", [
            self.client(label, label, rssi) for label, rssi in (
                ("Missing", None), ("Valid", 254), ("Repeated", None),
                ("Too large", None), ("Too small", None), ("Malformed", None),
            )
        ]))

    async def test_empty_and_invalid_polls(self):
        self.assertEqual(await self.parse(self.fixture["empty"]), self.snapshot("empty"))
        for label, response in {
            "wrong node": self.fixture["winner"].replace("1999", "2000"),
            "missing node with clients": self.fixture["winner"].replace("Node: 1999\r\n", ""),
            "missing node with no clients": self.fixture["empty"].replace("Node: 1999\r\n", ""),
            "repeated node": self.fixture["winner"].replace(
                "Node: 1999\r\n", "Node: 1999\r\nNode: 1999\r\n"
            ),
            "AMI error": "Response: Error\r\nMessage: No such node\r\n",
            "missing response": "",
            "empty identity": self.fixture["empty"] + "Client: \r\n",
            "duplicate identity": self.fixture["winner"] + "Client: Hill\r\nRSSI: 50\r\n",
            "ambiguous fallback": self.fixture["master"] + "Client: Hill Inactive\r\n",
        }.items():
            with self.subTest(label=label):
                self.assertEqual(await self.parse(response), self.snapshot("error"))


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
        database = SimpleNamespace(description=lambda name: None)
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
                        self.assertEqual(json.loads(message), {
                            "version": 1, "node": 1000, "state": "reconnecting", "clients": [],
                        })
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

    async def test_voter_repeats_notices_during_ami_connection_and_stops_on_cancel(self):
        for startup in (True, False):
            with self.subTest(startup=startup):
                module, stream = self.make_streams()[1]
                ami = AsyncMock()
                connecting = asyncio.Event()
                pending_login = asyncio.Event()

                async def connect():
                    connecting.set()
                    await pending_login.wait()

                ami.asl_create_connection.side_effect = connect
                stream.ami = ami
                stream.connections.add(object())
                parser = AsyncMock()
                parser.parse_voter_data.side_effect = ami_conn.AMIException("offline")

                with (
                    patch.object(module, "RECONNECT_NOTICE_INTERVAL", 0.02),
                    patch.object(module.ami_conn, "AMI", return_value=ami),
                    patch.object(module, "serve", return_value=AsyncMock()),
                    patch.object(module.ami_parser, "AMIParser", return_value=parser),
                    stream.voter_ws.subscribe() as subscriber,
                ):
                    run = stream.main if startup else stream.broadcast
                    task = asyncio.create_task(run())
                    try:
                        await asyncio.wait_for(connecting.wait(), 1)
                        for _ in range(3):
                            message = await asyncio.wait_for(subscriber.receive(), 1)
                            self.assertEqual(json.loads(message), {
                                "version": 1, "node": 1000, "state": "reconnecting", "clients": [],
                            })
                        ami.asl_create_connection.assert_awaited_once()
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)

                    with self.assertRaises(TimeoutError):
                        await asyncio.wait_for(subscriber.receive(), 0.1)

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
                else:
                    empty = {"version": 1, "node": 1000, "state": "empty", "clients": []}
                    poll.side_effect = [ami_conn.AMIException("offline"), empty]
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
                    self.assertEqual(json.loads(error), {
                        "version": 1, "node": 1000, "state": "reconnecting", "clients": [],
                    })
                    self.assertEqual(json.loads(recovery), empty)


if __name__ == "__main__":
    unittest.main()
