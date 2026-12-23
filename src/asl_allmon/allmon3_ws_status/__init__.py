#!/usr/bin/python3
# almon3.py - Monitor ASL Asterisk server for events
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
import json
import logging
import time
from websockets.legacy.server import serve
from .. import ami_conn, ami_parser, ws_broadcaster


__BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)

class NodeStatusWS:
    """ Node status WS client """

    def __init__(self, node, node_config, nodedb, web_config):
        self.node_id = node
        self.node_config = node_config
        self.nodedb = nodedb
        self.ami = None
        self.connections = set()
        self.web_config = web_config
        self.bcast_ws = ws_broadcaster.WebsocketBroadcaster()

    async def handler(self, websocket):
        await self.bcast_ws.handler(websocket, self.connections, f"status node {self.node_id}")

    def _publish_ami_error(self):
        message = dict.fromkeys(self.node_config.node_mon_list, "ERROR")
        message["ERROR"] = "Allmon3 is trying to re-establish this connection..."
        self.bcast_ws.publish_error(json.dumps(message))

    # Websocket broadcaster
    async def broadcast(self):
        log.debug("enter node_status_broadcast()")
        asl_ok = True
        parser = ami_parser.AMIParser(self.ami)
        last_socket_send = time.monotonic()

        while True:
            if asl_ok:
                try:
                    if len(self.connections) > 0:
                        log.debug("Node %s - status_connections: %s", self.node_id, len(self.connections))
                        last_socket_send = time.monotonic()
                        for c_node in self.node_config.node_mon_list:
                            log.debug("broadcasting %s", c_node)
                            await parser.parse_xstat(c_node, self.nodedb.node_database, self.node_config.node_mon_list)
                            await parser.parse_saw_stat(c_node, self.node_config.node_mon_list)
                            message = json.dumps(self.node_config.node_mon_list[c_node])
                            self.bcast_ws.publish(f"{{ \"{c_node}\" : {message} }}", key=c_node)
                    else:
                        log.debug("Node %s: status_connections: 0", self.node_id)
                        now = time.monotonic()
                        if ( now - last_socket_send ) > 60 :
                            log.debug("Node %s: sending keepalive command", self.node_id)
                            await parser.asl_cmd("core show version")
                            last_socket_send = time.monotonic()

                    # Sleep for the polling time
                    log.debug("status asyncio.sleep(%s)", self.node_config.pollinterval)
                    await asyncio.sleep(self.node_config.pollinterval)

                except ami_conn.AMIException as e:
                    log.warning("ami_conn socket problem for node %s: %s", self.node_id, e)
                    self._publish_ami_error()
                    asl_ok = False
                except Exception:
                    log.exception("Node %s: status polling failed", self.node_id)
                    await asyncio.sleep(self.node_config.pollinterval)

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
                    raise NodeStatusWSException(
                        f"Node {self.node_id}: could not reestablish AMI after {retry_counter} retries"
                    )

    # Primary broadcaster
    async def main(self):
        log.debug("enter node_status_main(%s)", self.node_config.node)

        port = self.node_config.monport
        self.ami = ami_conn.AMI(self.node_config.host, self.node_config.port,
                                self.node_config.user, self.node_config.password)
        try:
            async with serve(
                self.handler,
                host=self.web_config.ws_bind_addr,
                port=port,
                **ws_broadcaster.SERVER_OPTIONS,
            ):
                log.info("broadcasting status for %s on port %s",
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


class NodeStatusWSException(Exception):
    """ exception class """
