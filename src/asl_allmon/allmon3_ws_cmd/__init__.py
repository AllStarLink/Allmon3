#!/usr/bin/python3
# almon3.py - Monitor ASL Asterisk server for events
#
# Copyright(C) 2023-2026 AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
import base64
import logging
import re
from websockets.legacy.server import serve
from websockets import exceptions as ws_exceptions
from .. import ami_conn, ami_parser, transport

__BUILD_ID = "1.99.1"
log = logging.getLogger(__name__)

class NodeCmdWS:
    """ Node command WS client """

    __MAX_MSG_LEN = 256
    MAX_ACTIVE = 4
    MAX_ACTIVE_GLOBAL = 32
    active_global = 0
    RECEIVE_TIMEOUT = 5
    COMMAND_TIMEOUT = 25
    SEND_TIMEOUT = 10
    CLOSE_TIMEOUT = 0.5

    def __init__(self, node, node_config, web_config):
        self.node_id = node
        self.node_config = node_config
        self.web_config = web_config
        self.active = 0

    async def authorize(self, path, headers):
        return transport.authorize_command(self.node_config, path, headers)

    async def handler(self, websocket):
        # Admission belongs to the worker that owns the AMI operation. Closing
        # the HTTP connection must not release a still-running command's slot.
        if self.active >= self.MAX_ACTIVE or NodeCmdWS.active_global >= self.MAX_ACTIVE_GLOBAL:
            await self.__send_response(websocket, "ERR: Command capacity exhausted")
            return
        self.active += 1
        NodeCmdWS.active_global += 1
        try:
            await self._handle_admitted(websocket)
        finally:
            self.active -= 1
            NodeCmdWS.active_global -= 1

    async def _handle_admitted(self, websocket):
        try:
            async with asyncio.timeout(self.RECEIVE_TIMEOUT):
                message = await websocket.recv()
        except TimeoutError:
            log.warning("Timed out waiting for a command for node %s", self.node_id)
            await self.__send_response(websocket, "ERR: Timed out waiting for a command")
            return
        except ws_exceptions.ConnectionClosed:
            return

        try:
            response = await self.__run_command(message)
        except (UnicodeError, ValueError):
            log.warning("Invalid command message for node %s", self.node_id)
            response = "ERR: Invalid command message"
        except TimeoutError:
            log.warning("AMI command timed out for node %s", self.node_id)
            response = "ERR: Asterisk command timed out"
        except (ami_conn.AMIException, OSError) as error:
            log.warning("AMI command failed for node %s at %s:%s",
                self.node_id, self.node_config.host, self.node_config.port)
            if isinstance(error.__cause__, TimeoutError):
                response = "ERR: Asterisk command timed out"
            else:
                response = "ERR: Asterisk command service unavailable"
        except Exception as error:
            log.warning("Command failed for node %s (%s)", self.node_id, type(error).__name__)
            response = "ERR: Asterisk command failed"

        await self.__send_response(websocket, response)

    async def __run_command(self, message):
        if not isinstance(message, str):
            return "ERR: Expected a text command"
        cmd = message
        if len(cmd) > self.__MAX_MSG_LEN:
            return f"ERR: cmd > {self.__MAX_MSG_LEN} chars not permitted"
        if not re.match(r"^(core +show|iax2|rpt|voter|database|susb|radio)(?: |$)", cmd):
            return "ERR: last command not a supported type"
        if any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in cmd):
            return "ERR: Expected a single command"

        ami = ami_conn.AMI(self.node_config.host, self.node_config.port,
            self.node_config.user, self.node_config.password)
        dispatched = False
        try:
            async with asyncio.timeout(self.COMMAND_TIMEOUT):
                if not await ami.asl_create_connection():
                    raise ami_conn.AMIException("Unable to connect to AMI")
                parser = ami_parser.AMIParser(ami)
                dispatched = True
                response = await parser.asl_cmd(cmd)
        except (TimeoutError, ami_conn.AMIException, OSError):
            if dispatched:
                log.warning("AMI command outcome is unknown for node %s", self.node_id)
                return "ERR: Command outcome unknown"
            raise
        finally:
            await ami.close()

        return base64.b64encode(response.encode("UTF-8")).decode("ASCII")

    async def __send_response(self, websocket, response):
        try:
            async with asyncio.timeout(self.SEND_TIMEOUT):
                await websocket.send(response)
        except TimeoutError:
            log.warning("Timed out sending command response for node %s", self.node_id)
            websocket.transport.abort()
            try:
                async with asyncio.timeout(self.CLOSE_TIMEOUT):
                    await websocket.wait_closed()
            except TimeoutError:
                log.warning("Command socket close timed out for node %s", self.node_id)
        except ws_exceptions.ConnectionClosed:
            log.debug("Command peer disconnected for node %s", self.node_id)


    async def main(self):
        async with serve(
            self.handler,
            host = "127.0.0.1",
            port = self.node_config.cmdport,
            process_request=self.authorize,
            logger=transport.COMMAND_LOG,
            max_size = 4096,
            close_timeout = self.CLOSE_TIMEOUT,
            ):
            await asyncio.Future()

class NodeCmdWSException(Exception):
    """ specific Exception for class """
