#!/usr/bin/python3
# almon3.py - Monitor ASL Asterisk server for events
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import time
from websockets.exceptions import NegotiationError
from websockets.legacy.server import WebSocketServerProtocol, serve
from .. import ami_conn, ami_parser, ws_broadcaster

__BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)

VOTER_SUBPROTOCOL = f"allmon3.voter.v{ami_parser.VOTER_SCHEMA}"
RECONNECT_NOTICE_INTERVAL = 2


class VoterServerProtocol(WebSocketServerProtocol):
    def process_subprotocol(self, headers, available_subprotocols):
        protocol = super().process_subprotocol(headers, available_subprotocols)
        if protocol != VOTER_SUBPROTOCOL:
            raise NegotiationError(
                f"Required WebSocket subprotocol {VOTER_SUBPROTOCOL}. "
                "Reload the voter page or upgrade your Allmon3 voter client."
            )
        return protocol


class NodeVoterWS:
    """ Node voter WS client """

    def __init__(self, node, node_config, web_config):
        self.node_id = node
        self.node_config = node_config
        self.ami = None
        self.connections = set()
        self.web_config = web_config
        self.voter_ws = ws_broadcaster.WebsocketBroadcaster()

    async def handler(self, websocket):
        await self.voter_ws.handler(websocket, self.connections, f"voter node {self.node_id}")

    @asynccontextmanager
    async def _announce_recovery(self):
        snapshot = ami_parser.voter_snapshot(self.node_id, "reconnecting")
        message = json.dumps(snapshot)
        self.voter_ws.publish_error(message)

        async def repeat_notice():
            # Keep the voter stream current while AMI connects or waits to retry.
            while True:
                await asyncio.sleep(RECONNECT_NOTICE_INTERVAL)
                self.voter_ws.publish_error(message)

        task = asyncio.create_task(repeat_notice())
        try:
            yield
        finally:
            task.cancel()
            # Subscribers joining after recovery should start with the next poll.
            self.voter_ws.error = None
            await asyncio.gather(task, return_exceptions=True)

    # Websocket broadcaster
    async def broadcast(self):
        log.debug("enter node_voter_broadcast()")
        asl_ok = True
        parser = ami_parser.AMIParser(self.ami)
        last_socket_send = time.monotonic()

        while True:
            if asl_ok:
                try:
                    if len(self.connections) > 0:
                        log.debug("node %s voter connections: %d", self.node_id, len(self.connections))
                        last_socket_send = time.monotonic()
                        snapshot = await parser.parse_voter_data(self.node_id)
                        message = json.dumps(snapshot)
                        if snapshot["state"] == "error":
                            self.voter_ws.publish_error(message)
                        else:
                            self.voter_ws.publish(message)

                    else:
                        log.debug("node %s voter connections: %s", self.node_id, len(self.connections))
                        now = time.monotonic()
                        if ( now - last_socket_send ) > 60 :
                            log.debug("Node %s: sending keepalive command", self.node_id)
                            await parser.asl_cmd("core show version")
                            last_socket_send = time.monotonic()

                    # Sleep for the polling time
                    log.debug("voter asyncio.sleep(%s)", self.node_config.vpollinterval)
                    await asyncio.sleep(self.node_config.vpollinterval)

                except ami_conn.AMIException as e:
                    log.warning("ami_conn socket problem for node %s: %s", self.node_id, e)
                    asl_ok = False

            else:
                async with self._announce_recovery():
                    await self.ami.close()
                    retry_counter = 0
                    retry_count = self.node_config.retrycount
                    retry_interval = self.node_config.retryinterval
                    while retry_count == -1 or retry_counter < retry_count:
                        log.info("Node %s: waiting %s seconds before AMI retry",
                                 self.node_id, retry_interval)
                        await asyncio.sleep(retry_interval)
                        retry_counter += 1
                        try:
                            if await self.ami.asl_create_connection():
                                log.info("Node %s: AMI reconnected after %d retries",
                                         self.node_id, retry_counter)
                                asl_ok = True
                                break
                        except ami_conn.AMIException as error:
                            log.warning("Node %s: AMI retry %d failed: %s",
                                        self.node_id, retry_counter, error)
                    else:
                        raise NodeVoterWSException(
                            f"Node {self.node_id}: could not reestablish AMI after {retry_counter} retries"
                        )

    # Primary broadcaster
    async def main(self):
        log.debug("enter node_voter_main()")

        port = self.node_config.voterports[self.node_id]
        self.ami = ami_conn.AMI(self.node_config.host, self.node_config.port,
                                self.node_config.user, self.node_config.password)
        try:
            async with serve(
                self.handler,
                host="127.0.0.1",
                port=port,
                create_protocol=VoterServerProtocol,
                subprotocols=[VOTER_SUBPROTOCOL],
                **ws_broadcaster.SERVER_OPTIONS,
            ):
                log.info("broadcasting voter for %s on port %s",
                        self.node_id, port)
                async with self._announce_recovery():
                    while True:
                        try:
                            if await self.ami.asl_create_connection():
                                break
                        except ami_conn.AMIException as error:
                            log.warning("Node %s: AMI login failed: %s", self.node_id, error)
                        log.warning("Node %s: AMI unavailable at %s:%s, retrying in %s seconds",
                                    self.node_id, self.node_config.host, self.node_config.port,
                                    self.node_config.retryinterval)
                        await asyncio.sleep(self.node_config.retryinterval)

                await self.broadcast()
        finally:
            await self.ami.close()


class NodeVoterWSException(Exception):
    """ exception for class """
