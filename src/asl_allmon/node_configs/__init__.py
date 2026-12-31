#!/usr/bin/python3
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import configparser
import logging
import math
import re
from urllib.parse import unquote, unquote_plus, urljoin, urlsplit

_BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)


class ASLNodeConfigException(Exception):
    """Invalid or ambiguous node configuration."""


def _invalid(section, key):
    return ASLNodeConfigException(f"Invalid node configuration [{section}] {key}")


def _validate_plugin_url(value, base_path):
    unsafe = r"[\x00-\x1f\x7f-\x9f\\]"
    escape = r"%[0-9a-fA-F]{2}"

    def decode(component, decoder):
        if re.search(r"%(?![0-9a-fA-F]{2})", component):
            raise ValueError()
        decoded = decoder(component, errors="strict")
        if re.search(unsafe, decoded) or re.search(escape, decoded):
            raise ValueError()
        return decoded

    if value != value.strip() or "#" in value or re.search(unsafe, value):
        raise ValueError()
    path, _, query = value.partition("?")
    if not path or path.startswith("//") or re.match(r"^[^/]*:", path):
        raise ValueError()
    for segment in path.split("/"):
        decoded = decode(segment, unquote)
        if "/" in decoded or decoded in (".", ".."):
            raise ValueError()
    for pair in query.split("&"):
        key, _, item = pair.partition("=")
        if decode(key, unquote_plus).lower() in ("node", "cmdport", "embedloc"):
            raise ValueError()
        decode(item, unquote_plus)

    directory = "/" if path.startswith("/") else base_path
    origin = "https://allmon3.invalid"
    resolved = urlsplit(urljoin(origin + directory, value))
    if (resolved.scheme, resolved.netloc) != ("https", "allmon3.invalid"):
        raise ValueError()
    if not resolved.path.startswith(directory):
        raise ValueError()


def _plugins(config, section, base_path):
    pairs = {}
    off = False
    for key in config[section]:
        if key in ("iframepre", "iframepost"):
            log.warning("Obsolete node configuration [%s] %s ignored", section, key)
        elif key == "plugins":
            off = config.get(section, key, raw=True).lower() == "off"
            if not off:
                raise _invalid(section, key)
        elif key.startswith("plugin."):
            match = re.fullmatch(r"plugin\.([a-z0-9_-]+)\.(url|location)", key)
            if not match:
                raise _invalid(section, key)
            name, field = match.groups()
            value = config.get(section, key, raw=True)
            if field == "url":
                try:
                    _validate_plugin_url(value, base_path)
                except ValueError:
                    raise _invalid(section, key) from None
            elif value not in ("before", "after", "both"):
                raise _invalid(section, key)
            pairs.setdefault(name, {"name": name})[field] = value
    if off and pairs:
        raise _invalid(section, "plugins")
    for name, entry in pairs.items():
        for field in ("url", "location"):
            if field not in entry:
                raise _invalid(section, f"plugin.{name}.{field}")
    return list(pairs.values()) if pairs or off else None


class NodeConfigs:
    """Transport ownership and effective plugins for displayed nodes."""

    def __init__(self, config_file, filter_list=None, base_path="/"):
        config = configparser.ConfigParser()
        # Normalize ASCII case only. Unicode spellings must not become ASCII names.
        config.optionxform = lambda key: key.translate(
            str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
        )
        try:
            with open(config_file, encoding="utf-8") as source:
                config.read_file(source)
        except configparser.DuplicateOptionError as error:
            raise _invalid(error.section, error.option) from None
        except (configparser.Error, UnicodeError):
            raise ASLNodeConfigException("Invalid node configuration syntax") from None

        self.all_nodes = []
        self.nodes = {}
        self.colo_nodes = {}
        self.plugins = {}
        plugin_settings = {}
        owners = {}
        colocated = {}
        for section in config.sections():
            if not re.fullmatch(r"[1-9][0-9]{0,9}", section):
                raise _invalid(section, "node")
            node = int(section)
            plugin_settings[node] = _plugins(config, section, base_path)
            if "colocated_on" in config[section]:
                colocated[node] = config.get(section, "colocated_on", raw=True)
                continue
            members = config.get(section, "multinodes", fallback=section, raw=True)
            for raw_member in members.split(","):
                member = raw_member.strip()
                if not re.fullmatch(r"[1-9][0-9]{0,9}", member):
                    raise _invalid(section, "multinodes")
                number = int(member)
                if number in owners:
                    raise _invalid(section, "multinodes")
                owners[number] = node

        for member, owner in colocated.items():
            if str(owners.get(member)) != owner or member == owners.get(member):
                raise _invalid(member, "colocated_on")
        for section in config.sections():
            node = int(section)
            if node in colocated:
                continue
            if owners.get(node, node) != node:
                raise _invalid(section, "multinodes")
            if filter_list is not None and section not in filter_list:
                continue
            details = AllmonNodeConfig(node, config[section])
            self.nodes[node] = details
            self.all_nodes.append(node)
            self.plugins[node] = plugin_settings[node] or []
            if len(details.nodes_on_host) <= 1:
                continue
            for member in details.nodes_on_host:
                if member != node:
                    self.colo_nodes[member] = node
                    self.all_nodes.append(member)
                    override = plugin_settings.get(member)
                    self.plugins[member] = self.plugins[node] if override is None else override


class AllmonNodeConfig:
    """A node's transport configuration."""

    def __init__(self, node, config):

        # create instance vars for all optional items
        self.node = int(node)
        self.host = str()
        self.port = int()
        self.user = str()
        self.password = str()
        self.monport = int(0)
        self.cmdport = int(0)
        self.voterports = dict()
        self.pollinterval = float(1)
        self.vpollinterval = float(1)
        self.retryinterval = int(15)
        self.retrycount = -1
        self.votertitle = str()
        self.nodes_on_host = set()
        self.node_mon_list = dict()

        if not "host" in config:
            raise ASLNodeConfigException(f"Missing required attribute host= for {self.node}")
        self.host = config["host"]

        if not "user" in config:
            raise ASLNodeConfigException(f"Missing required attribute user= for {self.node}")
        self.user = config["user"]

        if not "pass" in config:
            raise ASLNodeConfigException(f"Missing required attribute pass= for {self.node}")
        self.password = config["pass"]

        if not "port" in config:
            self.port = 5038
        else:
            self.port = int(config["port"])

        if "pollinterval" in config:
            self.pollinterval = float(config["pollinterval"])
            if not math.isfinite(self.pollinterval) or self.pollinterval <= 0:
                raise _invalid(node, "pollinterval")

        if "vpollinterval" in config:
            self.vpollinterval = float(config["vpollinterval"])

        if "retryinterval" in config:
            self.retryinterval = int(config["retryinterval"])

        if "retrycount" in config:
            self.retrycount = int(config["retrycount"])

        if "voters" in config:
            if not math.isfinite(self.vpollinterval) or self.vpollinterval <= 0:
                raise ASLNodeConfigException(
                    f"vpollinterval must be a finite positive number for {self.node}"
                )
            self.voter = True
            for v in re.split(r',', config["voters"]):
                self.voterports.update({ int(v) : -1 })
        else:
            self.voter = False

        if "multinodes" in config:
            for mn in re.split(r',', config["multinodes"]):
                self.nodes_on_host.add(int(mn))
                self.node_mon_list.update({ int(mn): {
                    "ME" : int(mn) , "DESC" : None , "RXKEYED" : False, "TXKEYED" : False ,
                    "TXEKEYED" : False, "CONNKEYED" : False, "CONNKEYEDNODE" : None , "CONNS" : None }})
        else:
            self.nodes_on_host.add(node)
            self.node_mon_list.update({ node : {
                    "ME" : self.node , "DESC" : None , "RXKEYED" : False, "TXKEYED" : False ,
                    "TXEKEYED" : False, "CONNKEYED" : False, "CONNKEYEDNODE" : None , "CONNS" : None }})
