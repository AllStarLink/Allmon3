import asyncio
import logging
from contextlib import contextmanager

from websockets.exceptions import ConnectionClosed, ConnectionClosedError


log = logging.getLogger(__name__)
SEND_TIMEOUT = 10
CLOSE_TIMEOUT = 5
SERVER_OPTIONS = {
    "ping_interval": 20,
    "ping_timeout": 20,
    "close_timeout": CLOSE_TIMEOUT,
}


class _Subscription:
    def __init__(self, error):
        self.pending = {}
        self.error = error
        self.ready = asyncio.Event()
        self.dropped = 0
        if error is not None:
            self.ready.set()

    def publish(self, key, message):
        if key in self.pending:
            self.dropped += 1
        self.pending[key] = message
        self.ready.set()

    def publish_error(self, message):
        self.dropped += len(self.pending)
        self.pending.clear()
        self.error = message
        self.ready.set()

    async def receive(self):
        await self.ready.wait()
        if self.error is not None:
            message, self.error = self.error, None
        else:
            # Preserve enqueue order across keys, even when a key is updated.
            message = self.pending.pop(next(iter(self.pending)))
        if self.error is None and not self.pending:
            self.ready.clear()
        return message


class WebsocketBroadcaster:
    """Fan out current snapshots without retaining history for lagging clients."""

    def __init__(self):
        self.subscribers = set()
        self.error = None

    @contextmanager
    def subscribe(self):
        subscriber = _Subscription(self.error)
        self.subscribers.add(subscriber)
        try:
            yield subscriber
        finally:
            self.subscribers.discard(subscriber)

    def publish(self, message, *, key=None):
        self.error = None
        for subscriber in self.subscribers:
            subscriber.publish(key, message)

    def publish_error(self, message):
        self.error = message
        for subscriber in self.subscribers:
            subscriber.publish_error(message)

    async def _send(self, websocket, subscriber, stream):
        loop = asyncio.get_running_loop()
        next_report = loop.time() + 60
        while True:
            message = await subscriber.receive()
            async with asyncio.timeout(SEND_TIMEOUT):
                await websocket.send(message)
            if loop.time() >= next_report:
                log.debug("%s WebSocket %s: active=%d dropped=%d",
                          stream, websocket.remote_address, len(self.subscribers), subscriber.dropped)
                next_report = loop.time() + 60

    async def handler(self, websocket, connections, stream):
        peer = websocket.remote_address
        send_timed_out = False
        connections.add(websocket)
        try:
            with self.subscribe() as subscriber:
                sender = asyncio.create_task(self._send(websocket, subscriber, stream))
                closed = asyncio.create_task(websocket.wait_closed())
                try:
                    done, _ = await asyncio.wait(
                        (sender, closed), return_when=asyncio.FIRST_COMPLETED
                    )
                    if sender in done:
                        sender.result()
                    if closed in done:
                        closed.result()
                        if websocket.close_code not in (1000, 1001, 1005):
                            log.debug("%s WebSocket %s closed with code %s",
                                      stream, peer, websocket.close_code)
                finally:
                    sender.cancel()
                    closed.cancel()
                    await asyncio.gather(sender, closed, return_exceptions=True)
                    log.debug("%s WebSocket %s disconnected after dropping %d snapshots",
                              stream, peer, subscriber.dropped)
        except TimeoutError:
            log.warning("%s WebSocket send to %s exceeded %s seconds",
                        stream, peer, SEND_TIMEOUT)
            send_timed_out = True
            # Abrupt termination reports a failed stream to the browser.
            websocket.transport.abort()
        except ConnectionClosedError as error:
            log.warning("%s WebSocket %s closed with an error: %s", stream, peer, error)
        except (ConnectionClosed, asyncio.IncompleteReadError):
            log.debug("%s WebSocket %s closed", stream, peer)
        finally:
            connections.discard(websocket)
            try:
                async with asyncio.timeout(CLOSE_TIMEOUT):
                    if send_timed_out:
                        # Let the protocol observe the abort before serve() closes it.
                        await websocket.wait_closed()
                    else:
                        await websocket.close()
            except TimeoutError:
                log.warning("%s WebSocket close for %s exceeded %s seconds",
                            stream, peer, CLOSE_TIMEOUT)
                websocket.transport.abort()
