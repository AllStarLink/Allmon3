#!/usr/bin/python3
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

from aiohttp import web
from aiohttp_session import get_session, setup
from aiohttp_session import SimpleCookieStorage
import asyncio
import base64
import inspect
import binascii
from itertools import cycle
import json
import logging
import re
from websockets import exceptions as ws_exceptions
from websockets.legacy.client import connect
from .. import node_configs, security, web_configs

__BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)

class ServerWS:
    """ Node command WS client """

    COMMAND_TIMEOUT = 30
    LOGIN_TIMEOUT = 30
    HTTP_FLUSH_TIMEOUT = 10
    WS_CLOSE_TIMEOUT = 0.5
    SESSION_CLEANUP_INTERVAL = 60
    MAX_COMMAND_LENGTH = 256
    MAX_COMMAND_RESPONSE = 6 * 1024 * 1024

    def __init__(self, configs_web, configs_node, server_security):
        self.config_web = configs_web
        self.config_nodes = configs_node
        self.httpserver = web.Application(middlewares=[self.__flush_response])
        self.server_security = server_security
        self.pending_commands = 0

    @web.middleware
    async def __flush_response(self, request, handler):
        try:
            response = await handler(request)
        except web.HTTPException as error:
            response = error
        try:
            async with asyncio.timeout(self.HTTP_FLUSH_TIMEOUT):
                await response.prepare(request)
                await response.write_eof()
        except TimeoutError:
            log.warning("Timed out flushing %s response", request.path)
            if request.transport is not None:
                request.transport.abort()
        return response

    @staticmethod
    def __get_json_error(message):
        return f"{{ \"ERROR\" : \"{message}\" }}"

    @staticmethod
    def __get_json_success(message):
        if re.match(r'^[\{\[]', message):
            return f"{{ \"SUCCESS\" : {message} }}"
        return f"{{ \"SUCCESS\" : \"{message}\" }}"

    @staticmethod
    def __get_json_security(message):
        return f"{{ \"SECURITY\" : \"{message}\" }}"

    ##
    ## Security Auth Functions
    ##
    async def __proc_auth(self, request):
        try:
            c = request.url.path.split("/")
            r_json = None
            if c[2] == "check":
                session = await get_session(request)
                r_json = self.__get_json_security("No Session")
                if self.server_security.refresh_session(session.get("auth_sess")):
                    r_json = self.__get_json_success("Logged In")
                elif "auth_sess" in session:
                    session.invalidate()

            elif c[2] == "logout":
                session = await get_session(request)
                self.server_security.destroy_session(session.get("auth_sess"))
                session.invalidate()
                r_json = self.__get_json_security("No Session")

        except (IndexError, KeyError):
            log.debug("IndexError/KeyError")
            r_json = None

        if r_json:
            return web.Response(text=r_json, content_type="text/json")

        return web.Response(status=400)

    async def __proc_login(self, request):
        try:
            async with asyncio.timeout(self.LOGIN_TIMEOUT):
                req = await request.post()
        except TimeoutError:
            log.warning("Timed out reading login request")
            response = web.json_response(
                {"SECURITY": "Login request timed out"}, content_type="text/json"
            )
            response.force_close()
            return response
        session = await get_session(request)
        self.server_security.destroy_session(session.get("auth_sess"))

        if "X-Forwarded-For" in request.headers:
            client_ip = request.headers.get("X-Forwarded-For")
        else:
            client_ip = request.remote

        is_valid = self.server_security.validate(req.get("user"), req.get("pass"))
        if is_valid:
            session_id = self.server_security.create_session(client_ip, req.get("user"))
            session["auth_sess"] = session_id
            r_txt = self.__get_json_success("OK")
            log.info("successful login by user %s from %s",
                req.get("user"), client_ip)
        else:
            r_txt = self.__get_json_security("invalid user or pass")
            session.invalidate()
            log.info("invalid login %s from %s",
                req.get("user"), client_ip)

        return web.Response(text=r_txt, content_type="text/json")

    ##
    ## Node Functions
    ##

    async def __proc_node(self, request):
        try:
            c = request.url.path.split("/")
            r_txt = None
            if c[2] == "listall":
                r_txt = self.__proc_node_listall()

            elif re.match(r"^[0-9]+$", c[2]):
                node = int(c[2])
                if int(c[2]) in self.config_nodes.colo_nodes:
                    node = self.config_nodes.colo_nodes[int(c[2])]

                if c[3] == "config":
                    log.debug("self.__proc_node_config(%s)", node)
                    r_txt = self.__proc_node_config(node)

                if c[3] == "voter":
                    log.debug("self.__proc_voter_config(%s, %s)", node, int(c[2]))
                    r_txt = self.__proc_voter_config(node, int(c[2]))

        except (IndexError, KeyError):
            log.debug("IndexError/KeyError")
            r_txt = None

        if r_txt:
            r_json = self.__get_json_success(r_txt)
            return web.Response(text=r_json, content_type="text/json")

        return web.Response(status=400)

    def __proc_node_listall(self):
        ret = []
        for n in self.config_nodes.all_nodes:
            ret.append(int(n))
        return json.dumps(ret)

    def __proc_node_config(self, node):
        nc = dict()
        nc.update({ "statport" : self.config_nodes.nodes[node].monport })
        nc.update({ "cmdport" : self.config_nodes.nodes[node].cmdport })
        nc.update({ "iframepre" : self.config_nodes.nodes[node].iframepre })
        nc.update({ "iframepost" : self.config_nodes.nodes[node].iframepost })
        return json.dumps(nc)

    def __proc_voter_config(self, conf_node, voter_node):
        try:
            vc = dict()
            vc.update({ "voterport" : self.config_nodes.nodes[conf_node].voterports[voter_node] })
            if voter_node in self.config_web.voter_titles:
                vc.update({ "votertitle" : self.config_web.voter_titles[voter_node] })
            else:
                vc.update({ "votertitle" : f"Voter {voter_node}" })
            return json.dumps(vc)

        except Exception as e:
            log.error(e)
            return None

    ##
    ## UI Customizations
    ##

    async def __proc_ui(self, request):
        try:
            c = request.url.path.split("/")
            r_txt = None
            if c[2] == "custom":
                if c[3] == "html":
                    r_txt = self.__proc_ui_html()
                elif c[3] == "menu":
                    if self.config_web:
                        r_txt = self.config_web.menu
                        if r_txt == "":
                            r_txt = "{}"
                    else:
                        r_txt = "{}"
                elif c[3] == "overrides":
                    r_txt = json.dumps(self.config_web.node_overrides)
                elif c[3] == "commands":
                    r_txt = json.dumps(self.config_web.commands)
                elif c[3] == "nodecommands":
                    if c[4] in self.config_web.per_node_commands:
                        r_txt = json.dumps(self.config_web.per_node_commands[c[4]])
                    else:
                        r_txt = "{}"

        except (IndexError, KeyError):
            log.exception("index error")
            r_txt = None

        except Exception as e:
            log.debug(e)

        if r_txt:
            r_json = self.__get_json_success(r_txt)
            return web.Response(text=r_json, content_type="text/json")

        return web.Response(status=400)

    def __proc_ui_html(self):
        ui_html = dict()
        ui_html.update({ "HEADER_TITLE" : self.config_web.header_title })
        ui_html.update({ "HEADER_LOGO" : self.config_web.header_logo })
        ui_html.update({ "HOME_BUTTON_URL" : self.config_web.home_loc })
        ui_html.update({ "CONFIG_MENU_SINGLE_TARGET" : self.config_web.menu_target })
        return json.dumps(ui_html)

    ##
    ## Cmd Prep Process
    ##
    async def __proc_cmd(self, request):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.COMMAND_TIMEOUT
        self.pending_commands += 1
        node = None
        reading_request = True
        try:
            async with asyncio.timeout_at(deadline):
                req = await request.post()
                reading_request = False
                session = await get_session(request)
                auth = self.server_security.refresh_session(session.get("auth_sess"))
                if auth is None:
                    return self.__command_response("ERROR", "user not authorized")

                try:
                    node = int(req.get("node"))
                except (TypeError, ValueError):
                    return self.__command_response("ERROR", "Invalid node number")

                cmd = req.get("cmd")
                if not isinstance(cmd, str) or not cmd:
                    return self.__command_response("ERROR", "Missing command")
                if len(cmd) > self.MAX_COMMAND_LENGTH:
                    return self.__command_response(
                        "ERROR", f"cmd > {self.MAX_COMMAND_LENGTH} chars not permitted"
                    )

                user = auth.user
                if (user in self.server_security.restricted_users
                        and f"{user}{node}" not in self.server_security.restrictdb):
                    log.info("%s restricted from commands on node %s", user, node)
                    return self.__command_response("ERROR", "user not authorized")

                config_node = self.config_nodes.colo_nodes.get(node, node)
                config = self.config_nodes.nodes.get(config_node)
                if config is None:
                    return self.__command_response("ERROR", "Unknown node")
                if not config.password:
                    log.warning("Missing command configuration for node %s", node)
                    return self.__command_response("ERROR", "Node command service unavailable")

                encoded = "".join(chr(ord(x) ^ ord(y)) for x, y in zip(cmd, cycle(config.password)))
                payload = base64.b64encode(encoded.encode("UTF-8")).decode("ASCII")
                websocket = await connect(
                    f"ws://localhost:{config.cmdport}",
                    close_timeout=self.WS_CLOSE_TIMEOUT,
                    max_size=self.MAX_COMMAND_RESPONSE,
                )
                try:
                    await websocket.send(payload)
                    message = await websocket.recv()
                finally:
                    # Keep teardown within the same deadline if the peer stalls.
                    close_budget = min(self.WS_CLOSE_TIMEOUT, deadline - loop.time())
                    await self.__close_command_socket(websocket, close_budget)

                if not isinstance(message, str) or not message:
                    log.warning("Invalid command response for node %s", node)
                    return self.__command_response("ERROR", "Invalid node command response")
                if message.startswith("ERR:"):
                    log.warning("Node %s rejected command", node)
                    return self.__command_response("ERROR", message.removeprefix("ERR:").strip())
                try:
                    decoded = base64.b64decode(message, validate=True)
                except (binascii.Error, ValueError):
                    log.warning("Invalid command response for node %s", node)
                    return self.__command_response("ERROR", "Invalid node command response")
                if decoded.startswith(b"ERR:"):
                    log.warning("Asterisk rejected command for node %s", node)
                    error = decoded[4:].decode("UTF-8", errors="replace").strip()
                    return self.__command_response("ERROR", error)
                return self.__command_response("SUCCESS", message)

        except TimeoutError:
            log.warning("Command request timed out for node %s", node)
            response = self.__command_response("ERROR", "Command timed out")
            if reading_request:
                response.force_close()
            return response
        except web.HTTPException as error:
            log.warning("Could not read command request: %s", error.status)
            response = self.__command_response("ERROR", error.reason)
            response.force_close()
            return response
        except (OSError, ws_exceptions.WebSocketException) as error:
            log.warning("Command service failed for node %s: %s", node, type(error).__name__)
            return self.__command_response("ERROR", "Node command service unavailable")
        except Exception:
            log.exception("Command request failed for node %s", node)
            return self.__command_response("ERROR", "Command request failed")
        finally:
            self.pending_commands -= 1

    @staticmethod
    def __command_response(key, message):
        return web.json_response({key: message}, content_type="text/json")

    @staticmethod
    async def __close_command_socket(websocket, close_budget):
        if close_budget <= 0:
            websocket.transport.abort()
            return

        # Legacy websockets close() may absorb cancellation during its handshake.
        # Waiting on a separate task keeps the caller's deadline independent.
        close_task = asyncio.create_task(websocket.close())
        try:
            await asyncio.wait((close_task,), timeout=close_budget)
            if close_task.done():
                close_task.result()
        finally:
            if not close_task.done():
                websocket.transport.abort()
                close_task.cancel()

    async def __session_cleanup(self, app):
        task = asyncio.create_task(self.__expire_sessions())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def __expire_sessions(self):
        while True:
            await asyncio.sleep(self.SESSION_CLEANUP_INTERVAL)
            expired = self.server_security.expire_sessions()
            log.debug(
                "HTTP command and session stats: pending_commands=%d sessions=%d expired=%d",
                self.pending_commands, len(self.server_security.session_db), expired,
            )

    ##
    ## Server Logic
    ##
    async def start_http(self):

        # Session
        setup(self.httpserver, SimpleCookieStorage())
        self.httpserver.cleanup_ctx.append(self.__session_cleanup)

        # Handlers for different API commands
        api_routes = [
            web.post("/cmd", self.__proc_cmd),
            web.post("/login", self.__proc_login),
            web.get(r"/auth/{cmd:.*}", self.__proc_auth),
            web.get(r"/node/{cmd:.*}", self.__proc_node),
            web.get(r"/ui/{cmd:.*}", self.__proc_ui)
            ]
        self.httpserver.add_routes(api_routes)
        # Debian 12's aiohttp predates handler cancellation on disconnect.
        options = {}
        if "handler_cancellation" in inspect.signature(web.Server).parameters:
            options["handler_cancellation"] = True
        runner = web.AppRunner(self.httpserver, **options)
        await runner.setup()
        try:
            site = web.TCPSite(runner,
                self.config_web.ws_bind_addr,
                self.config_web.http_port)
            await site.start()
        except BaseException:
            await runner.cleanup()
            raise
        return runner

    async def main(self):
        runner = await self.start_http()
        try:
            await asyncio.Future()
        finally:
            await runner.cleanup()


class ServerWSException(Exception):
    """ specific Exception for class """
