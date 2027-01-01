import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from asl_allmon import ami_parser, node_db


class PhonebookTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = node_db.ASLNodeDB()
        self.requests = []
        self.responses = asyncio.Queue()
        self.clock = 100
        app = web.Application()
        app.router.add_post("/phonebook", self.handle)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.enterContext(patch.object(node_db, "PHONEBOOK", str(server.make_url("/phonebook"))))
        self.enterContext(patch.object(node_db, "REQUEST_INTERVAL", 0))
        clock = self.enterContext(patch.object(node_db, "time"))
        clock.monotonic.side_effect = lambda: self.clock
        self.worker = asyncio.create_task(self.db.db_updater())
        self.addAsyncCleanup(self.stop_worker)

    async def stop_worker(self):
        self.worker.cancel()
        await asyncio.gather(self.worker, return_exceptions=True)

    async def handle(self, request):
        self.assertTrue(request.headers["User-Agent"].startswith("Allmon3/"))
        nodes = (await request.json())["nodes"]
        self.requests.append(nodes)
        if getattr(self, "stall", False):
            await self.release.wait()
        if not self.responses.empty():
            return self.responses.get_nowait()
        return web.json_response([
            dict(node=n, callsign="TEST", frequency=None, location="Somewhere")
            for n in nodes
        ])

    async def wait_until(self, condition, timeout=2):
        async with asyncio.timeout(timeout):
            while not condition():
                if self.worker.done():
                    await self.worker
                await asyncio.sleep(0.005)

    async def test_shared_cache_and_expiry(self):
        for _ in range(3):
            self.assertEqual(self.db.description("2000"), "Resolving...")
        await self.wait_until(lambda: not self.db._pending)
        self.clock += 3599
        self.db.configure({"2000": "Override"})
        self.assertEqual(self.db.description("2000"), "Override")
        self.db.configure({})
        self.assertEqual(self.db.description("2000"), "TEST Somewhere")
        self.assertEqual(self.requests, [[2000]])
        self.clock += 1
        self.responses.put_nowait(web.json_response([
            dict(node=2000, callsign="NEW", frequency="146.520", location=None)
        ]))
        self.assertEqual(self.db.description("2000"), "Resolving...")
        await self.wait_until(lambda: not self.db._pending)
        self.assertEqual(self.db.description("2000"), "NEW 146.520")
        self.assertEqual(self.requests, [[2000], [2000]])

    async def test_missing_node_does_not_hide_others(self):
        self.responses.put_nowait(web.json_response({"detail": "Node 2001 not found"}, status=404))
        for node in range(2000, 2102):
            self.db.description(str(node))
        await self.wait_until(lambda: not self.db._pending)
        self.assertEqual([len(batch) for batch in self.requests], [100, 100, 1])
        self.assertIsNone(self.db.description("2001"))
        self.assertEqual(self.db.description("2101"), "TEST Somewhere")
        self.assertFalse(self.db._pending)

    async def test_failure_backoff_and_recovery(self):
        for response in (web.json_response([], status=429), web.json_response([{"node": 2002}])):
            self.responses.put_nowait(response)
            with self.assertLogs(node_db.log, level="WARNING"):
                self.db.description("2000")
                await self.wait_until(lambda: not self.db._pending)
            self.assertFalse(self.db._cache)
            self.assertEqual(self.db._retry_at, self.clock + 60)
            self.clock += 59
            self.assertEqual(self.db.description("2000"), "Temporarily cannot resolve")
            self.assertFalse(self.db._pending)
            self.clock += 1
        self.db.description("2000")
        await self.wait_until(lambda: not self.db._pending)
        self.assertEqual(self.db.description("2000"), "TEST Somewhere")

    async def test_stalled_phonebook(self):
        self.stall = True
        self.release = asyncio.Event()
        try:
            with self.assertLogs(node_db.log, level="WARNING"):
                self.assertEqual(self.db.description("2000"), "Resolving...")
                await self.wait_until(lambda: bool(self.requests))
                await self.wait_until(lambda: not self.db._pending, timeout=3)
            self.assertEqual(self.db.description("2000"), "Temporarily cannot resolve")
            self.assertEqual(self.db.description("2001"), "Temporarily cannot resolve")
            self.assertIsNone(self.db.description("1999"))
            self.assertEqual(self.requests, [[2000]])
        finally:
            self.release.set()
        self.clock += 60
        self.assertEqual(self.db.description("2000"), "Resolving...")
        await self.wait_until(lambda: not self.db._pending)
        self.assertEqual(self.db.description("2000"), "TEST Somewhere")
        self.assertEqual(self.requests, [[2000], [2000]])

    async def test_status_poll(self):
        self.db.configure({"2002": "Local"})
        ami = AsyncMock()
        ami.asl_cmd_response.return_value = "".join(
            f"Conn: {name} X OUT 00:00:01 ESTABLISHED\n"
            for name in ("2001", "2002", "1999", "3000001", "123-P", "Client")
        )
        parser = ami_parser.AMIParser(ami)
        parser.get_node_uptime = AsyncMock(return_value=1)
        parser.get_echolink_name = AsyncMock(return_value="EchoLink")
        status = {2000: {}}
        await parser.parse_xstat(2000, self.db, status)
        self.assertEqual(status[2000]["DESC"], "Resolving...")
        self.assertEqual(status[2000]["CONNS"]["2001"]["DESC"], "Resolving...")
        await self.wait_until(lambda: not self.db._pending)
        await parser.parse_xstat(2000, self.db, status)
        self.assertEqual(self.requests, [[2001, 2000]])
        self.assertEqual(status[2000]["DESC"], "TEST Somewhere")
        self.assertEqual([row["DESC"] for row in status[2000]["CONNS"].values()], [
            "TEST Somewhere", "Local", "Private or Unavailable", "EchoLink",
            "Allstar Telephone Portal User", "Direct Client",
        ])
