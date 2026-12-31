% allmon3-voter-client(1) allmon3-voter-client @@HEAD-DEVELOP@@
% Jason McCormick
% May 2023

# NAME
allmon3-voter-client - Monitor the output of an allmon3 voter websocket

# SYNOPSIS
usage: allmon3-voter-client [-h] host port

Print Allmon3 voter v1 JSON snapshots from the specified WebSocket port

positional arguments:

**host**
: FQDN or IP address of the allmon3 to test

**port**
: websocket port of the allmon3 voter to test

optional arguments:

**-h**, **\-\-help**
: show this help message and exit

# DESCRIPTION
**allmon3-voter-client** listens to the voter websocket of a running
allmon3 and prints one full JSON snapshot per line. Each snapshot
has a version, a node number, a state, and the current list of receiver
clients. The states are **ok**, **empty**, **reconnecting**, and **error**.

The client requires the **allmon3.voter.v1** WebSocket subprotocol.
Use a server and a voter client that both support voter v1.
Terminate with Ctrl+C.

The websocket ports are logged when allmon3 starts.

# BUGS
Report bugs to https://github.com/AllStarLink/Allmon3/issues

# COPYRIGHT
Copyright (C) 2023 Jason McCormick and AllStarLink
under the terms of the AGPL v3.
