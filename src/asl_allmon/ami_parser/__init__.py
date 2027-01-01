#!/usr/bin/python3
#
# Copyright(C) 2023-2026 AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
import logging
import re
from ..ami_conn import AMIException

_BUILD_ID = "1.99.3"
log = logging.getLogger(__name__)

VOTER_SCHEMA = 1
_VOTER_CLIENT = re.compile(r"(?s)(.+?)(\s+[Mm]ix)?(\s+Master)?(\s+ActiveMaster)?(\s+Inactive)?")


def voter_snapshot(node, state):
    return {"version": VOTER_SCHEMA, "node": node, "state": state, "clients": []}


## Command Execution Portions
##

# Wrapper for asl_cmd_response to handle ACTION:COMMAND
class AMIParser:
    """ parser for messages to/from Asterisk AMI for ASL """

    def __init__(self, ami_conn):
        self.__ami_conn = ami_conn

    def set_ami_conn(self, ami_conn):
        log.debug("enter set_ami_conn()")
        self.__ami_conn = ami_conn

    async def asl_cmd(self, cmdstr):
        log.debug("enter asl_cmd()")

        try:
            cmd = f"ACTION: COMMAND\r\nCOMMAND: {cmdstr}\r\n"
            c_response = await self.__ami_conn.asl_cmd_response(cmd)

            # For Asterisk 20/ASL3 look for Output:
            if  re.match(r"^Response\:\s+Error\s", c_response):
                output = re.search(r"^.*Output:\s+(.*)", c_response, re.MULTILINE)
                if output:
                    return "ERR: {}".format(output.group(1))

            # For Asterisk 20/ASL3 we look for Output: lines
            if  re.match(r"^Response\:\s+Success\s", c_response):
                output = re.split("\r\n", c_response)
                r = "OK:\r\n"
                for l in output:
                    if re.match(r"^Output:\s", l):
                        output = re.search(r"^Output:\s(.*)$", l)
                        r += output.group(1) + "\r\n"
                return r

            # For Asterisk 1.4/Classic ASL we have to assume the ordering
            # and there's no valid command check
            if  re.match(r"^Response\:\s+Follows\s", c_response):
                cmd_output = re.sub(r"Response:\s+Follows\s+Privilege:\s+Command\s+", "", c_response)
                if not re.match(r"No such command", cmd_output) and not re.match(r"Unknown action name", cmd_output):
                    return f"OK:\r\n{cmd_output}"

                return f"ERR:\r\n{cmd_output}"

            return "ERR: command output responded with something I didn't understand"

        except Exception as e:
            log.error("asl_cmd() exception %s", e.__class__)
            raise

    ##
    ## Status Broadcasting Functions
    ##

    # Parse the (String) response from a SawStat command
    async def parse_saw_stat(self, curr_node, node_mon_list):
        log.debug("enter parse_saw_stat(%s)", curr_node)

        # Clear the CONNKEYED* status
        node_mon_list[curr_node].update( { "CONNKEYED" : False } )
        node_mon_list[curr_node].update( { "CONNKEYEDNODE" : False } )

        sawstat_cmd = f"ACTION: RptStatus\r\nCOMMAND: SawStat\r\nNODE: {curr_node}\r\n"
        response = await self.__ami_conn.asl_cmd_response(sawstat_cmd)
        # Process the SawStat message
        ra = re.split(r'[\n\r]+', response)
        for l in ra:
            if re.match("^Conn", l):
                ce = re.split(r"\s+", l)
                # Conn: NODE PTT SEC_SINCE_KEY SEC_SINCE_UNKEY
                if ce[1] in node_mon_list[curr_node]["CONNS"]:
                    node_mon_list[curr_node]["CONNS"][ce[1]].update( { "PTT" : ce[2] , "SSK" : ce[3] , "SSU" : ce[4] } )
                    if int(ce[2]) == 1:
                        node_mon_list[curr_node].update( { "CONNKEYED" : True } )
                        node_mon_list[curr_node].update( { "CONNKEYEDNODE" : ce[1] } )
        log.debug("exiting parse_saw_stat(%s)", curr_node)

    # Query/Parse Echolink Node Info
    async def get_echolink_name(self, echolink_id):
        log.debug("enter get_echolink_name(%s)", echolink_id)
        try:
            echolink_id = re.sub(r"^0", "", echolink_id[-6:])
            elnodecmd = "ACTION: COMMAND\r\nCOMMAND: echolink dbget nodename %s\r\n" % (echolink_id)
            el_info_full = await self.__ami_conn.asl_cmd_response(elnodecmd)

            # ASL3 behaves normally, HamVOIP has incorrect behavior to overcome
            if re.match(r"^Response:\s+Success", el_info_full):
                # This is an modern node
                ra = re.split(r'[\n\r]+', el_info_full)
                for l in ra:
                    if re.match(r"Error.*not\sfound", l):
                        return "Not in DB - Echolink"
                    if re.match(r"^Output", l) or re.match(r"^[0-9]+\|", l):
                        ell = re.split(r'\|', l)
                        log.debug("exiting get_echolink_name(%s)", echolink_id)
                        return "%s - Echolink" % (ell[1])

            elif re.match(r"^Response:\s+Follows", el_info_full):
                # This is a HamVOIP/quirk node
                el_info = el_info_full.splitlines()
                for l in el_info:
                    if re.match(r"Error.*not\sfound", l):
                        return "Not in DB - Echolink"
                    if re.match(r"^[0-9]+\|", l):
                        ell = re.split(r'\|', l)
                        elid = "%s - Echolink" % (ell[1])
                        log.debug(f"Echolink ID: {elid}")
                        log.debug("exiting get_echolink_name(%s)", echolink_id)
                        return elid
        except AMIException:
            # A failed AMI exchange invalidates the stream for subsequent polls.
            raise
        except IndexError as e:
            log.debug(f"get_echolink_name exception IndexError: {e}")
            log.debug("Invalid response about echolink - exiting get_echolink_name")
            return "Echolink DB Error"
        except Exception as e:
            log.error(e)
            return "No Database Information"

        return "No Database Information"
        log.debug("exiting get_echolink_name(%s)", echolink_id)

    # Parse the (String) response from XStat command
    async def parse_xstat(self, curr_node, node_database, node_mon_list):
        log.debug("entering parse_xstat(%s)", curr_node)
        conn_count = 0
        rens = re.compile(r'\s', re.MULTILINE)
        renol = re.compile(r'LinkedNodes:', re.MULTILINE)

        # {
        #    NODE : {
        #       IP : str            (ip adderss)
        #       DIR : str           (direction of link)
        #       CTIME: str          (connection time)
        #       CSTATE: str         (connection state)
        #       PTT : TRUE|FALSE    (current PTT state)
        #       SSK : int           (sec since key)
        #       SSU : int           (sec since unkey)
        #       MODE : str          (mode)
        #   } ,
        #    NODE { ... } ,
        #    ...
        # }
        node_conns = {}

        xstat_cmd = f"ACTION: RptStatus\r\nCOMMAND: XStat\r\nNODE: {curr_node}\r\n"
        xstat = await self.__ami_conn.asl_cmd_response(xstat_cmd)
        ra = re.split(r'[\n\r]+', xstat)
        for l in ra:
            if re.match("^Conn", l):
                ce = l.replace("Conn: ", "").rsplit(maxsplit=6)
                nname = ce[0].strip()

                # If the array has 6 elements, it's a node with an IP. If it's
                # only 5 then there's no IP. It's all space delimited so... fun...
                if len(ce) == 6:
                    nip = ce[2].strip()
                    ndir = ce[3].strip()
                    nctime = ce[4].strip()
                    ncstate = ce[5].strip()
                elif len(ce) == 5:
                    nip = None
                    ndir = ce[2].strip()
                    nctime = ce[3].strip()
                    ncstate = ce[4].strip()
                else:
                    emsg = "parsing RptStatus XStat failed with a malformed Conn: entry"
                    log.error(emsg)
                    raise AMIParserException(emsg)

                node_conns.update( { nname : {} } )
                node_conns[nname].update( { "IP" : nip , "DIR" : ndir , "CTIME" : nctime ,
                    "CSTATE" : ncstate , "PTT" : False, "SSK" : -1, "SSU" : -1, "MODE" : "UNSET"} )

                description = node_database.description(nname)
                if description is not None:
                    node_conns[nname]["DESC"] = description

                # Connections of 3nnnnnn are Echolink
                elif re.match(r'^3[0-9]{6}$', nname):
                    ename = await self.get_echolink_name(nname)
                    node_conns[nname]["DESC"] = ename

                # Connections ending in -P treat as phone portal
                elif re.match(r'^.*\-P$', nname):
                    node_conns[nname].update( { "DESC" : "Allstar Telephone Portal User",
                        "MODE" : "Transceive" } )

                # Anything else starting with a letter treat as a direct client
                elif re.match(r'[A-Za-z]', nname):
                    node_conns[nname].update( { "DESC" : "Direct Client" } )

                # Finally anything else is unknown
                else:
                    node_conns[nname]["DESC"] = "Private or Unavailable"

                conn_count += 1

            elif re.match(r"^LinkedNodes:", l):
                for link in l.split(","):
                    link = rens.sub("", link)
                    link = renol.sub("", link)
                    if re.match(r"^[A-Z]\S+", link):
                        ns = re.search(r'^([A-Z])(\S+)', link)
                        if ns.group(2) in node_conns:
                            if ns.group(1) == "T":
                                node_conns[ns.group(2)].update( { "MODE" : "Transceive" } )
                            elif ns.group(1) == "R":
                                node_conns[ns.group(2)].update( { "MODE" : "Monitor" } )
                            elif ns.group(1) == "C":
                                node_conns[ns.group(2)].update( { "MODE" : "Connecting" } )
                            else:
                                node_conns[ns.group(2)].update( { "MODE" : "Unknown" } )
            elif re.match(r"^Var:\sRPT_TXKEYED=1", l):
                node_mon_list[curr_node].update( { "TXKEYED" : True } )
            elif re.match(r"^Var:\sRPT_TXEKEYED=1", l):
                node_mon_list[curr_node].update( { "TXEKEYED" : True } )
            elif re.match(r"^Var:\sRPT_RXKEYED=1", l):
                node_mon_list[curr_node].update( { "RXKEYED" : True } )
            elif re.match(r"^Var:\sRPT_TXKEYED=0", l):
                node_mon_list[curr_node].update( { "TXKEYED" : False } )
            elif re.match(r"^Var:\sRPT_TXEKEYED=0", l):
                node_mon_list[curr_node].update( { "TXEKEYED" : False } )
            elif re.match(r"^Var:\sRPT_RXKEYED=0", l):
                node_mon_list[curr_node].update( { "RXKEYED" : False } )

        if conn_count == 0:
            log.debug("no nodes connected")
        else:
            log.debug("processed %s connections", conn_count)

        description = node_database.description(str(curr_node))
        if description is None:
            description = "Private" if int(curr_node) < 2000 else "Unavailable"
        node_mon_list[curr_node]["DESC"] = description
        node_mon_list[curr_node]["CONNS"] = node_conns

        node_mon_list[curr_node]["UPTIME"] = await self.get_node_uptime()

        log.debug("exiting parse_xstat(%s)", curr_node)

    async def parse_voter_data(self, curr_node):
        """Return a full VoterStatus snapshot for the requested node."""
        command = f"ACTION: VoterStatus\r\nNODE: {curr_node}\r\n"
        response = await self.__ami_conn.asl_cmd_response(command)

        snapshot = voter_snapshot(curr_node, "error")
        clients = {}
        aliases = {}
        current_client = None
        seen_rssi = False
        voted = None
        seen_response = False
        seen_node = False

        for line in response.split("\n"):
            key, separator, value = line.partition(":")
            key = key.strip().lower()
            value = value.strip()

            if key == "response":
                if seen_response or value.lower() != "success":
                    return snapshot
                seen_response = True
            elif key == "node":
                if seen_node or value != str(curr_node):
                    return snapshot
                seen_node = True
            elif key == "voted":
                if voted is not None:
                    return snapshot
                voted = value
                current_client = None
            elif key == "client":
                if not value or value in clients:
                    return snapshot

                # chan_voter appends these fields in a fixed order to the
                # display name, but reports the bare name in Voted.
                name, mix, master, active_master, inactive = _VOTER_CLIENT.fullmatch(value).groups()
                aliases.setdefault(name, []).append(value)
                current_client = {
                    "id": value,
                    "label": name + (master or "") + (active_master or ""),
                    "rssi": None,
                    "voted": False,
                    "mix": mix is not None,
                    "inactive": inactive is not None,
                }
                clients[value] = current_client
                seen_rssi = False
            elif key == "rssi" and current_client is not None:
                reading = re.fullmatch(r"0*([0-9]{1,3})", value)
                current_client["rssi"] = None
                if not seen_rssi and separator and reading:
                    rssi = int(reading[1])
                    if rssi <= 255:
                        current_client["rssi"] = rssi
                seen_rssi = True

        if not (seen_response and seen_node):
            return snapshot

        if voted in clients:
            clients[voted]["voted"] = True
        elif voted in aliases:
            matches = aliases[voted]
            if len(matches) != 1:
                return snapshot
            clients[matches[0]]["voted"] = True

        snapshot["state"] = "ok" if clients else "empty"
        snapshot["clients"] = list(clients.values())
        return snapshot

    async def get_node_uptime(self):
        """ Seconds since app_rpt started, or -1 if it isn't reported """
        log.debug("enter get_node_uptime()")
        # RptStatus works for any logged-in AMI user; "core show uptime" needs write = command
        rptstat_cmd = "ACTION: RptStatus\r\nCOMMAND: RptStat\r\n"
        response = await self.__ami_conn.asl_cmd_response(rptstat_cmd)
        uptime = parse_rpt_uptime(response)
        log.debug("app_rpt uptime seconds: %d", uptime)
        return uptime

# app_rpt reports RptUptime as HH:MM:SS, with the hours running past 24
def parse_rpt_uptime(response):
    m = re.search(r"^RptUptime:\s+(\d+):(\d+):(\d+)\s*$", response, re.MULTILINE)
    if not m:
        return -1
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))

class AMIParserException(Exception):
    """ specific Exception for class """
