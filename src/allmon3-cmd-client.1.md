% allmon3-cmd-client(1) allmon3-cmd-client @@HEAD-DEVELOP@@
% Jason McCormick
% May 2023

# NAME
allmon3-cmd-client - Send a command through an allmon3 command websocket

# SYNOPSIS
usage: allmon3-cmd-client [-h] host port passwd cmd

Simple client to see that an allmon3 instance responds to commands
on the specified websocket port

positional arguments:

**host**
: FQDN or IP address of the allmon3 to test

**port**
: command websocket port of the allmon3 node to test

**passwd**
: ASL/AMI manager password of the node (pass= in allmon3.ini)

**cmd**
: Command to execute enclosed in double quotes

optional arguments:

**-h**, **\-\-help**
: show this help message and exit

# DESCRIPTION
**allmon3-cmd-client** sends an AMI command through the
command websocket of a node in a running allmon3 and prints
the reply. This script is only useful for AllStarLink Asterisk.
Terminate with ^c.

Only commands starting with "core show", "iax2", "rpt", "voter",
"database", "susb" or "radio" are accepted.

The websocket ports are logged when allmon3 starts.

# BUGS
Report bugs to https://github.com/AllStarLink/Allmon3/issues

# COPYRIGHT
Copyright (C) 2023 Jason McCormick and AllStarLink
under the terms of the AGPL v3.
