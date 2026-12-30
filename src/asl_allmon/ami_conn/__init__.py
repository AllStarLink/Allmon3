#!/usr/bin/python3
# almon3.py - Monitor ASL Asterisk server for events
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
import logging
import uuid

_BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)

_CONNECT_TIMEOUT = 10
_COMMAND_TIMEOUT = 15
_CLOSE_TIMEOUT = 1
_MAX_BANNER_BYTES = 1024
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_FRAME_END = b"\r\n\r\n"
_COMMAND_END = b"--END COMMAND--" + _FRAME_END


class AMI:
    """An Asterisk AMI connection."""

    def __init__(self, hostname, port, user, password):
        self.ami_host = hostname
        self.ami_port = port
        self.ami_user = user
        self.ami_pass = password
        self.socket = None
        self.ami_reader = None
        self.ami_writer = None
        self._read_buffer = bytearray()

    def _detach(self):
        writer = self.ami_writer
        self.ami_reader = None
        self.ami_writer = None
        self._read_buffer.clear()
        return writer

    def _abort(self):
        writer = self._detach()
        if writer is not None:
            writer.transport.abort()

    async def _read_until(self, delimiter, limit):
        # Retain bytes belonging to the next message and rescan only the
        # possible delimiter prefix after a read.
        search_from = 0
        while True:
            index = self._read_buffer.find(delimiter, search_from)
            if index != -1 and index + len(delimiter) <= limit:
                end = index + len(delimiter)
                data = self._read_buffer[:end]
                del self._read_buffer[:end]
                return data
            if len(self._read_buffer) >= limit:
                raise AMIException("message size limit exceeded")

            search_from = max(0, len(self._read_buffer) - len(delimiter) + 1)
            part = await self.ami_reader.read(min(8192, limit - len(self._read_buffer)))
            if not part:
                raise AMIException("connection closed before the end of the message")
            self._read_buffer.extend(part)

    async def _exchange(self, cmd):
        self.ami_writer.write(f"{cmd} ActionID: {uuid.uuid4()}\r\n\r\n".encode())
        await self.ami_writer.drain()
        response = await self._read_until(_FRAME_END, _MAX_RESPONSE_BYTES)

        # Classic Asterisk includes raw CLI output, which can contain blank
        # lines, before a dedicated end marker.
        first_line = response.partition(b"\r\n")[0]
        if (first_line.lower().split() == [b"response:", b"follows"]
                and not response.endswith(_COMMAND_END)):
            response.extend(await self._read_until(
                _COMMAND_END, _MAX_RESPONSE_BYTES - len(response)
            ))
        return response.decode()

    async def asl_create_connection(self):
        self._abort()
        try:
            async with asyncio.timeout(_CONNECT_TIMEOUT):
                self.ami_reader, self.ami_writer = await asyncio.open_connection(
                    self.ami_host, self.ami_port
                )
                banner = await self._read_until(b"\n", _MAX_BANNER_BYTES)
                if not banner.startswith(b"Asterisk Call Manager"):
                    raise AMIException("invalid Asterisk Call Manager banner")

                logon = (
                    f"ACTION: LOGIN\r\nUSERNAME: {self.ami_user}\r\n"
                    f"SECRET: {self.ami_pass}\r\nEVENTS: 0\r\n"
                )
                response = await self._exchange(logon)
                if not response.startswith("Response: Success\r\n"):
                    raise AMIException("AMI login rejected")
        except asyncio.CancelledError:
            self._abort()
            raise
        except (AMIException, OSError, TypeError, ValueError) as error:
            self._abort()
            if isinstance(error, TimeoutError):
                reason = "connection timed out"
            elif isinstance(error, AMIException):
                reason = str(error)
            else:
                reason = f"connection failed ({type(error).__name__})"
            log.warning("AMI %s:%s: %s", self.ami_host, self.ami_port, reason)
            raise AMIException(reason) from error
        return True

    async def asl_cmd_response(self, cmd):
        if self.ami_writer is None or self.ami_reader is None:
            raise AMIException(f"No active connection for {self.ami_host}:{self.ami_port}")

        try:
            async with asyncio.timeout(_COMMAND_TIMEOUT):
                return await self._exchange(cmd)
        except asyncio.CancelledError:
            self._abort()
            raise
        except (AMIException, OSError, ValueError) as error:
            self._abort()
            if isinstance(error, TimeoutError):
                reason = "command timed out"
            elif isinstance(error, AMIException):
                reason = str(error)
            else:
                reason = f"command failed ({type(error).__name__})"
            log.warning("AMI %s:%s: %s", self.ami_host, self.ami_port, reason)
            raise AMIException(reason) from error

    async def close(self):
        writer = self._detach()
        if writer is None:
            return

        try:
            async with asyncio.timeout(_CLOSE_TIMEOUT):
                writer.write(b"ACTION: Logoff\r\n\r\n")
                await writer.drain()
                writer.close()
                await writer.wait_closed()
        except asyncio.CancelledError:
            writer.transport.abort()
            raise
        except OSError as error:
            writer.transport.abort()
            log.warning("AMI %s:%s: shutdown failed (%s)",
                        self.ami_host, self.ami_port, type(error).__name__)


class AMIException(Exception):
    """Exceptions for the AMI class."""
