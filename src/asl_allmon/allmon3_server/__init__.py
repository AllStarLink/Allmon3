#!/usr/bin/python3
#
# Copyright(C) 2023-2026 AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

from aiohttp import web
import asyncio
import base64
import inspect
import binascii
import json
import logging
import re
from websockets import exceptions as ws_exceptions
from websockets.legacy.client import connect
from .. import transport
from ..auth_http import AuthHTTP, denied, error, invalid, scalar_form
from ..ami_parser import VOTER_SCHEMA

__BUILD_ID = "1.99.3"
log = logging.getLogger(__name__)

class ServerWS:
    """ Node command WS client """

    MAX_PENDING_COMMANDS = 32
    MAX_USER_COMMANDS = 4
    MAX_NODE_COMMANDS = 4
    COMMAND_TIMEOUT = 30
    HTTP_FLUSH_TIMEOUT = 10
    WS_CLOSE_TIMEOUT = 0.5
    SESSION_CLEANUP_INTERVAL = 60
    MAX_COMMAND_LENGTH = 256
    MAX_COMMAND_RESPONSE = 6 * 1024 * 1024

    def __init__(self, configs_web, configs_node, server_security):
        self.config_web = configs_web
        self.config_nodes = configs_node
        self.httpserver = web.Application(middlewares=[self.__flush_response])
        self.httpserver[transport.MONITOR_CONFIG] = configs_web
        self.httpserver[transport.MONITOR_SOCKETS] = set()
        self.httpserver[transport.MONITOR_ADMISSIONS] = {}
        self.httpserver.on_shutdown.append(transport.close_monitors)
        self.server_security = server_security
        self.auth = AuthHTTP(configs_web, server_security)
        self.pending_commands = 0
        self.command_users = {}
        self.command_nodes = {}

    @web.middleware
    async def __flush_response(self, request, handler):
        response = await handler(request)
        if isinstance(response, web.WebSocketResponse):
            return response
        try:
            async with asyncio.timeout(self.HTTP_FLUSH_TIMEOUT):
                await response.prepare(request)
                await response.write_eof()
        except ConnectionResetError:
            # BOOKWORM_COMPAT (Debian 12): aiohttp 3.8 continues disconnected
            # handlers. Recheck reset handling with cancellation always enabled.
            pass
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

    ##
    ## Node Functions
    ##

    async def __proc_node(self, request):
        try:
            c = request.path.split("/")
            r_txt = None
            if c[2] == "listall":
                r_txt = self.__proc_node_listall()

            elif re.match(r"^[0-9]+$", c[2]):
                member = int(c[2])
                node = self.config_nodes.colo_nodes.get(member, member)

                if c[3] == "config":
                    log.debug("self.__proc_node_config(%s)", node)
                    if node not in self.config_nodes.nodes:
                        return web.Response(status=404)
                    r_txt = self.__proc_node_config(node, member)

                if c[3] == "voter":
                    log.debug("self.__proc_voter_config(%s, %s)", node, int(c[2]))
                    r_txt = self.__proc_voter_config(node, int(c[2]))
                    if r_txt is None:
                        return web.Response(status=404)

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

    def __proc_node_config(self, owner, member):
        config = self.config_nodes.nodes[owner]
        return json.dumps({
            "statport": config.monport,
            "cmdport": config.cmdport,
            "plugins": self.config_nodes.plugins[member],
            "pollSeconds": config.pollinterval,
        })

    def __proc_voter_config(self, conf_node, voter_node):
        try:
            node_config = self.config_nodes.nodes[conf_node]
            port = node_config.voterports[voter_node]
        except KeyError:
            return None

        return json.dumps({
            "voterport": port,
            "votertitle": self.config_web.voter_titles.get(voter_node, f"Voter {voter_node}"),
            "voterSchema": VOTER_SCHEMA,
            "pollSeconds": node_config.vpollinterval,
        })

    ##
    ## UI Customizations
    ##

    async def __proc_ui(self, request):
        try:
            c = request.path.split("/")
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
        ctx = self.auth.context(request, mutate=True)
        if isinstance(ctx, web.Response):
            ctx.force_close()
            return ctx
        if ctx.session is None:
            response = error(401, "session_expired", "Sign in required")
            response.force_close()
            return response
        if self.pending_commands >= self.MAX_PENDING_COMMANDS:
            return error(429, "throttled", "Too many commands")
        self.pending_commands += 1
        reservation = None
        node = None
        category = "unknown"
        outcome = "denied"
        dispatched = False
        reading_request = True
        try:
            async with asyncio.timeout_at(deadline):
                rejection = await self.auth.authorize(ctx)
                if rejection is not None:
                    rejection.force_close()
                    return rejection
                req = await scalar_form(request)
                reading_request = False
                if set(req) != {"node", "cmd"} or not re.fullmatch(r"[1-9][0-9]{0,9}", req["node"]):
                    return invalid()
                node = int(req["node"])
                cmd = req["cmd"]
                if (not cmd.strip() or len(cmd) > self.MAX_COMMAND_LENGTH
                        or any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in cmd)):
                    return invalid()
                family = cmd.partition(" ")[0]
                if family in ("core", "iax2", "rpt", "voter", "database", "susb", "radio"):
                    category = family

                rejection = await self.auth.authorize(ctx)
                if rejection is not None:
                    return rejection
                if not self.server_security.allowed(ctx.session.user, node):
                    return denied()

                config_node = self.config_nodes.colo_nodes.get(node, node)
                config = self.config_nodes.nodes.get(config_node)
                if config is None:
                    return error(404, "not_found", "Unknown node")
                if not self.command_allowed(ctx.session.user, node, cmd):
                    return denied()
                user = ctx.session.user
                if (self.command_users.get(user, 0) >= self.MAX_USER_COMMANDS
                        or self.command_nodes.get(config_node, 0) >= self.MAX_NODE_COMMANDS):
                    return error(429, "throttled", "Too many commands")
                self.command_users[user] = self.command_users.get(user, 0) + 1
                self.command_nodes[config_node] = self.command_nodes.get(config_node, 0) + 1
                reservation = user, config_node
                ctx.session.last_activity = loop.time()
                websocket = await connect(
                    f"ws://127.0.0.1:{config.cmdport}",
                    extra_headers=transport.command_headers(config),
                    logger=transport.COMMAND_LOG,
                    close_timeout=self.WS_CLOSE_TIMEOUT,
                    max_size=self.MAX_COMMAND_RESPONSE,
                )
                try:
                    # Recheck at dispatch after the connection handshake.
                    rejection = await self.auth.authorize(ctx)
                    if rejection is not None:
                        return rejection
                    if not self.server_security.allowed(ctx.session.user, node):
                        return denied()
                    if not self.command_allowed(ctx.session.user, node, cmd):
                        return denied()
                    dispatched = True
                    await websocket.send(cmd)
                    message = await websocket.recv()
                finally:
                    close_budget = min(self.WS_CLOSE_TIMEOUT, deadline - loop.time())
                    await self.__close_command_socket(websocket, close_budget)

                outcome = "command_failed"
                if not isinstance(message, str) or not message:
                    return error(502, "command_failed", "Invalid node command response")
                if message.startswith("ERR:"):
                    reason = message.removeprefix("ERR:").strip()
                    if reason == "Command outcome unknown":
                        outcome = "outcome_unknown"
                        return error(503, outcome, reason)
                    return error(502, "command_failed", reason)
                try:
                    decoded = base64.b64decode(message, validate=True)
                except (binascii.Error, ValueError):
                    return error(502, "command_failed", "Invalid node command response")
                if decoded.startswith(b"ERR:"):
                    return error(502, "command_failed", decoded[4:].decode("UTF-8", errors="replace").strip())
                outcome = "accepted"
                return web.json_response({"SUCCESS": message}, headers={"Cache-Control": "no-store"})

        except TimeoutError:
            outcome = "outcome_unknown" if dispatched else "unavailable"
            response = error(503, outcome, "Command timed out")
            if reading_request:
                response.force_close()
            return response
        except (ValueError, AssertionError, UnicodeError, web.HTTPBadRequest):
            return invalid()
        except web.HTTPException:
            response = invalid()
            response.force_close()
            return response
        except (OSError, ws_exceptions.WebSocketException):
            outcome = "outcome_unknown" if dispatched else "unavailable"
            return error(503, outcome, "Node command service unavailable")
        except Exception:
            log.warning("Command request failed for node %s", node)
            outcome = "outcome_unknown" if dispatched else "unavailable"
            return error(503, outcome, "Command request failed")
        finally:
            self.pending_commands -= 1
            if reservation:
                for counts, key in zip((self.command_users, self.command_nodes), reservation):
                    counts[key] -= 1
                    if not counts[key]:
                        del counts[key]
            auth = getattr(ctx, "session", None)
            if auth:
                log.info("action=command provider=%s principal=%s node=%s category=%s outcome=%s",
                         auth.provider, auth.user, node, category, outcome)

    def command_allowed(self, user, node, command):
        # Restricted accounts may only use commands with a known target grammar.
        if user not in self.server_security.restrictions:
            return True
        parts = command.split()
        if len(parts) >= 3 and parts[0] == "rpt" and parts[1] in {
            "cmd", "stats", "lstats", "status", "nodes", "fun"
        }:
            return parts[2] == str(node)
        if len(parts) >= 3 and parts[0] == "database" and parts[1] in {
            "put", "show", "del", "deltree"
        }:
            return parts[2] in {f"allowlist/{node}", f"denylist/{node}"}
        return False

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
            await self.auth.close()

    async def __expire_sessions(self):
        while True:
            await asyncio.sleep(self.SESSION_CLEANUP_INTERVAL)
            await self.auth.expire()
            expired = self.server_security.expire_sessions()
            log.debug(
                "HTTP command and session stats: pending_commands=%d sessions=%d expired=%d",
                self.pending_commands, len(self.server_security.session_db), expired,
            )

    ##
    ## Server Logic
    ##
    def __mutation_handler(self, action):
        async def handler(request):
            return await self.auth.mutate(request, action)
        return handler

    async def start_http(self):

        self.httpserver.cleanup_ctx.append(self.__session_cleanup)

        # Handlers for different API commands
        api_routes = [
            web.post("/cmd", self.__proc_cmd),
            web.get("/auth/check", self.auth.check),
            web.get(r"/ws/{port:[1-9][0-9]{0,4}}", transport.monitor_gateway),
            web.get(r"/node/{cmd:.*}", self.__proc_node),
            web.get(r"/ui/{cmd:.*}", self.__proc_ui)
            ]
        self.httpserver.add_routes(api_routes)
        for path, action in (
            ("/login", self.auth.login),
            ("/auth/continue", self.auth.continue_login),
            ("/auth/restore", self.auth.restore),
            ("/auth/logout", self.auth.logout),
            ("/auth/revoke-all", self.auth.revoke_all),
        ):
            self.httpserver.router.add_post(path, self.__mutation_handler(action))
        # BOOKWORM_COMPAT (Debian 12): after dropping aiohttp 3.8, pass
        # handler_cancellation=True directly to AppRunner and remove inspect.
        options = {}
        if "handler_cancellation" in inspect.signature(web.Server).parameters:
            options["handler_cancellation"] = True
        runner = web.AppRunner(self.httpserver, **options)
        await runner.setup()
        try:
            site = web.TCPSite(runner,
                getattr(self.config_web, "master_bind_addr", "127.0.0.1"),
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
