"""Trust the local reverse proxy and expose only configured monitoring streams."""

import asyncio
from http import HTTPStatus
from ipaddress import ip_address
import logging
import re
import secrets
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web
from websockets.exceptions import WebSocketException
from websockets.legacy.client import connect


# BOOKWORM_COMPAT (Debian 12, aiohttp 3.8): replace _app_key calls with
# web.AppKey and remove this helper when Bookworm support ends.
def _app_key(name, value_type=object):
    if hasattr(web, "AppKey"):
        return web.AppKey(name, value_type)
    return name


MONITOR_CONFIG = _app_key("monitor_config")
MONITOR_SOCKETS = _app_key("monitor_sockets", set)
COMMAND_HEADER = "Authorization"
COMMAND_LOG = logging.getLogger(__name__ + ".command_socket")
# The WebSocket library's debug trace includes headers and message contents.
COMMAND_LOG.setLevel(logging.WARNING)
MONITOR_ADMISSIONS = _app_key("monitor_admissions", dict)
MAX_MONITORS = 256
MAX_MONITORS_PER_IP = 32
MONITOR_LIMIT = 1_000_000


def _origin(scheme, authority):
    if not re.fullmatch(r"(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?", authority):
        raise web.HTTPForbidden(text="Invalid request host")
    try:
        parsed = urlsplit(f"{scheme}://{authority}")
        port = parsed.port
    except ValueError:
        raise web.HTTPForbidden(text="Invalid request host") from None
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != (443 if scheme == "https" else 80):
        host += f":{port}"
    return f"{scheme}://{host}"


def validate_web_config(config):
    base = config.base_path
    if not re.fullmatch(r"/(?:[A-Za-z0-9._~-]+/)*", base) or any(
        segment in (".", "..") for segment in base.split("/")
    ):
        raise ValueError("BASE_PATH must be a root-relative directory ending in /")
    proxy_ips = config.trusted_proxies
    config.proxy_ips = frozenset(ip_address(ip.strip()) for ip in proxy_ips.split(",") if ip.strip())
    if config.public_origin:
        value = config.public_origin
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or value != f"{parsed.scheme}://{parsed.netloc}":
            raise ValueError("PUBLIC_ORIGIN must contain only scheme, host and optional port")
        try:
            config.public_origin = _origin(parsed.scheme, parsed.netloc)
        except web.HTTPForbidden:
            raise ValueError("Invalid PUBLIC_ORIGIN") from None


def request_context(request, config):
    peer = request.transport.get_extra_info("peername") if request.transport else None
    if not isinstance(peer, tuple):
        raise web.HTTPForbidden(text="Invalid proxy peer")
    try:
        address = ip_address(peer[0])
    except ValueError:
        raise web.HTTPForbidden(text="Invalid proxy peer") from None
    scheme = request.scheme
    proxies = getattr(config, "proxy_ips", frozenset((ip_address("127.0.0.1"), ip_address("::1"))))
    if address in proxies:
        proto = request.headers.getall("X-Forwarded-Proto", [])
        source = request.headers.getall("X-Forwarded-For", [])
        if proto or source:
            if len(proto) != 1 or proto[0] not in ("http", "https") or len(source) != 1:
                raise web.HTTPForbidden(text="Invalid proxy metadata")
            try:
                address = ip_address(source[0])
            except ValueError:
                raise web.HTTPForbidden(text="Invalid proxy address") from None
            scheme = proto[0]
    hosts = request.headers.getall("Host", [])
    if len(hosts) != 1:
        raise web.HTTPForbidden(text="Invalid request host")
    origin = _origin(scheme, hosts[0])
    canonical = getattr(config, "public_origin", "")
    # A canonical HTTPS URL still allows the same host over HTTP, subject to
    # the local-only HTTP policy and an exact HTTP Origin on mutations.
    if canonical:
        authority = urlsplit(canonical).netloc
        if origin != _origin(scheme, authority):
            raise web.HTTPForbidden(text="Unexpected public origin")
    return scheme == "https", origin, str(address), getattr(config, "base_path", "/")


def command_headers(config):
    return {COMMAND_HEADER: f"Bearer {config.command_token}"}


def authorize_command(config, path, headers):
    values = headers.get_all(COMMAND_HEADER)
    expected = command_headers(config)[COMMAND_HEADER]
    if path != "/" or len(values) != 1 or not secrets.compare_digest(values[0].encode(), expected.encode()):
        return HTTPStatus.FORBIDDEN, [], b"Internal command listener\n"
    return None


async def close_monitors(app):
    async with asyncio.TaskGroup() as group:
        for socket in tuple(app.get(MONITOR_SOCKETS, ())):
            group.create_task(socket.close(code=1001, message=b"Allmon3 restarting"))


async def monitor_gateway(request):
    config = request.app[MONITOR_CONFIG]
    _, _, ip, _ = request_context(request, config)
    counts = request.app[MONITOR_ADMISSIONS]
    if sum(counts.values()) >= MAX_MONITORS or counts.get(ip, 0) >= MAX_MONITORS_PER_IP:
        raise web.HTTPTooManyRequests(headers={"Retry-After": "5"})
    counts[ip] = counts.get(ip, 0) + 1
    try:
        return await _monitor_gateway(request)
    finally:
        counts[ip] -= 1
        if not counts[ip]:
            del counts[ip]


async def _monitor_gateway(request):
    config = request.app[MONITOR_CONFIG]
    _, origin, _, _ = request_context(request, config)
    port = int(request.match_info["port"])
    if request.raw_path != f"/ws/{port}" or port not in getattr(config, "monitor_ports", {}):
        raise web.HTTPNotFound()
    if request.headers.getall("Origin", []) != [origin]:
        raise web.HTTPForbidden(text="Unexpected WebSocket origin")
    protocol = config.monitor_ports[port]
    offers = [
        item.strip()
        for value in request.headers.getall("Sec-WebSocket-Protocol", [])
        for item in value.split(",")
    ]
    if protocol and protocol not in offers:
        raise web.HTTPBadRequest(text=f"Required WebSocket subprotocol {protocol}. Reload or upgrade Allmon3.")
    downstream = web.WebSocketResponse(
        protocols=[protocol] if protocol else (), heartbeat=20, max_msg_size=1024, timeout=3,
    )
    if not downstream.can_prepare(request).ok:
        raise web.HTTPBadRequest(text="WebSocket upgrade required")

    try:
        upstream = await connect(
            f"ws://127.0.0.1:{port}", subprotocols=[protocol] if protocol else None,
            open_timeout=3, close_timeout=1, max_size=MONITOR_LIMIT, max_queue=1,
        )
    except (OSError, TimeoutError, WebSocketException):
        raise web.HTTPServiceUnavailable(text="Monitor stream unavailable") from None

    sockets = request.app[MONITOR_SOCKETS]
    try:
        if upstream.subprotocol != protocol:
            raise web.HTTPServiceUnavailable(text="Monitor protocol unavailable")
        await downstream.prepare(request)
        sockets.add(downstream)

        async def read_browser():
            async for message in downstream:
                if message.type in (WSMsgType.TEXT, WSMsgType.BINARY):
                    await downstream.close(code=1008, message=b"Read-only stream")
                    break

        async def send_snapshots():
            async for snapshot in upstream:
                if isinstance(snapshot, str):
                    async with asyncio.timeout(10):
                        await downstream.send_str(snapshot)

        tasks = [asyncio.create_task(read_browser()), asyncio.create_task(send_snapshots())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        sockets.discard(downstream)
        await upstream.close()
        if downstream.prepared:
            await downstream.close()
    return downstream
