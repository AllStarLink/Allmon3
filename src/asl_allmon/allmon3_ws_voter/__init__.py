#!/usr/bin/python3
# almon3.py - Monitor ASL Asterisk server for events
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
import logging
import time
from websockets.legacy.server import serve
from .. import ami_conn, ami_parser, ws_broadcaster

__BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)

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

    def _publish_ami_error(self):
        self.voter_ws.publish_error(
            '<div class="p-3 my-2 text-warning-emphasis bg-warning-subtle '
            'border border-warning-subtle rounded-3">Allmon3 is trying to reconnect...</div>'
        )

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
                        message = await parser.parse_voter_data(self.node_id)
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
                    self._publish_ami_error()
                    asl_ok = False

            else:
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
                host=self.web_config.ws_bind_addr,
                port=port,
                **ws_broadcaster.SERVER_OPTIONS,
            ):
                log.info("broadcasting voter for %s on port %s",
                        self.node_id, port)
                was_unavailable = False
                while True:
                    try:
                        if await self.ami.asl_create_connection():
                            break
                    except ami_conn.AMIException as error:
                        log.warning("Node %s: AMI login failed: %s", self.node_id, error)
                    if not was_unavailable:
                        self._publish_ami_error()
                        was_unavailable = True
                    log.warning("Node %s: AMI unavailable at %s:%s, retrying in %s seconds",
                                self.node_id, self.node_config.host, self.node_config.port,
                                self.node_config.retryinterval)
                    await asyncio.sleep(self.node_config.retryinterval)

                await self.broadcast()
        finally:
            await self.ami.close()


class NodeVoterWSException(Exception):
    """ exception for class """
