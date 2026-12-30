#!/usr/bin/python3
# almon3.py - Monitor ASL Asterisk server for events
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
import base64
import binascii
import logging
import re
from websockets.legacy.server import serve
from websockets import exceptions as ws_exceptions
from .. import ami_conn, ami_parser

__BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)

class NodeCmdWS:
    """ Node command WS client """

    __MAX_MSG_LEN = 256
    RECEIVE_TIMEOUT = 5
    COMMAND_TIMEOUT = 25
    SEND_TIMEOUT = 10
    CLOSE_TIMEOUT = 0.5

    def __init__(self, node, node_config, web_config):
        self.node_id = node
        self.node_config = node_config
        self.web_config = web_config

    async def handler(self, websocket):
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
        except (AttributeError, binascii.Error, UnicodeError, ValueError):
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
        cmd = ami_parser.decrypt_msg(message, self.node_config.password)
        if len(cmd) > self.__MAX_MSG_LEN:
            return f"ERR: cmd > {self.__MAX_MSG_LEN} chars not permitted"
        if not re.match(r"^(core show|iax2|rpt|voter|database|susb|radio)", cmd):
            return "ERR: last command not a supported type"
        if "\r" in cmd or "\n" in cmd:
            return "ERR: Expected a single command"

        ami = ami_conn.AMI(self.node_config.host, self.node_config.port,
            self.node_config.user, self.node_config.password)
        try:
            async with asyncio.timeout(self.COMMAND_TIMEOUT):
                if not await ami.asl_create_connection():
                    raise ami_conn.AMIException("Unable to connect to AMI")
                parser = ami_parser.AMIParser(ami)
                response = await parser.asl_cmd(cmd)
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
            host = self.web_config.ws_bind_addr,
            port = self.node_config.cmdport,
            max_size = 4096,
            close_timeout = self.CLOSE_TIMEOUT,
            ):
            await asyncio.Future()

class NodeCmdWSException(Exception):
    """ specific Exception for class """
