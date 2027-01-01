import unittest
from types import SimpleNamespace

from aiohttp import ClientSession, WSServerHandshakeError, web
from aiohttp.test_utils import make_mocked_request
from websockets.legacy.server import serve

from asl_allmon import transport


class RequestContextTests(unittest.TestCase):
    def setUp(self):
        self.config = SimpleNamespace(
            public_origin="https://example.test", base_path="/allmon3/",
            trusted_proxies="127.0.0.1,::1",
        )
        transport.validate_web_config(self.config)

    def request(self, peer, **headers):
        connection = SimpleNamespace(get_extra_info=lambda name: (peer, 12345) if name == "peername" else None)
        return make_mocked_request(
            "GET", "/auth/check", headers={"Host": "example.test", **headers}, transport=connection,
        )

    def test_https_from_trusted_proxy(self):
        request = self.request("127.0.0.1", **{
            "X-Forwarded-Proto": "https", "X-Forwarded-For": "192.0.2.1",
        })
        self.assertEqual(transport.request_context(request, self.config),
                         (True, "https://example.test", "192.0.2.1", "/allmon3/"))

    def test_ignore_forwarded_headers_from_untrusted_peer(self):
        request = self.request("192.0.2.2", **{
            "X-Forwarded-Proto": "https", "X-Forwarded-For": "192.0.2.1",
        })
        self.assertEqual(transport.request_context(request, self.config),
                         (False, "http://example.test", "192.0.2.2", "/allmon3/"))

    def test_reject_ambiguous_proxy_metadata_and_host(self):
        for headers in (
            {"Host": "other.test"},
            {"X-Forwarded-Proto": "https"},
            {"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.0.2.1, 192.0.2.2"},
        ):
            with self.subTest(headers=headers), self.assertRaises(web.HTTPForbidden):
                transport.request_context(self.request("127.0.0.1", **headers), self.config)


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_access_and_protocol(self):
        protocol = "allmon3.voter.v1"

        async def monitor(socket):
            await socket.send("snapshot")
            await socket.wait_closed()

        async with serve(monitor, "127.0.0.1", 0, subprotocols=[protocol]) as upstream:
            port = upstream.sockets[0].getsockname()[1]
            config = SimpleNamespace(monitor_ports={port: protocol})
            app = web.Application()
            app[transport.MONITOR_CONFIG] = config
            app[transport.MONITOR_SOCKETS] = set()
            app[transport.MONITOR_ADMISSIONS] = {}
            app.router.add_get(r"/ws/{port:[1-9][0-9]{0,4}}", transport.monitor_gateway)
            app.on_shutdown.append(transport.close_monitors)
            runner = web.AppRunner(app)
            await runner.setup()
            try:
                site = web.TCPSite(runner, "127.0.0.1", 0)
                await site.start()
                origin = f"http://127.0.0.1:{runner.addresses[0][1]}"
                path = f"/ws/{port}"
                async with ClientSession(base_url=origin) as client:
                    for target, request_origin, protocols, code in (
                        ("/ws/1", origin, [protocol], 404),
                        (path + "?x=1", origin, [protocol], 404),
                        (path, "https://other.test", [protocol], 403),
                        (path, None, [protocol], 403),
                        (path, origin, [], 400),
                    ):
                        headers = {"Origin": request_origin} if request_origin else {}
                        with self.subTest(path=target, code=code), self.assertRaises(WSServerHandshakeError) as error:
                            await client.ws_connect(target, headers=headers, protocols=protocols)
                        self.assertEqual(error.exception.status, code)

                    async with client.ws_connect(path, origin=origin, protocols=[protocol]) as browser:
                        self.assertEqual(app[transport.MONITOR_ADMISSIONS], {"127.0.0.1": 1})
                        from unittest.mock import patch
                        for limit in ("MAX_MONITORS", "MAX_MONITORS_PER_IP"):
                            with patch.object(transport, limit, 1):
                                with self.assertRaises(WSServerHandshakeError) as rejected:
                                    await client.ws_connect(path, origin=origin, protocols=[protocol])
                                self.assertEqual(rejected.exception.status, 429)
                        self.assertEqual(browser.protocol, protocol)
                        self.assertEqual(await browser.receive_str(timeout=2), "snapshot")
            finally:
                await runner.cleanup()

    async def test_command_requires_internal_header(self):
        from websockets.datastructures import Headers

        config = SimpleNamespace(command_token="token")
        expected = transport.command_headers(config)
        self.assertIsNone(transport.authorize_command(config, "/", Headers(expected)))
        for path, values in (
            ("/", {}),
            ("/", {"Authorization": "Bearer invalid"}),
            ("/extra", expected),
        ):
            self.assertEqual(transport.authorize_command(config, path, Headers(values))[0], 403)
