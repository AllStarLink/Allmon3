% allmon3-status-client(1) allmon3-status-client @@HEAD-DEVELOP@@
% Jason McCormick
% May 2023

# NAME
allmon3-status-client - Monitor the output of an allmon3 status websocket

# SYNOPSIS
usage: allmon3-status-client [-h] [\-\-node NODE] host port

Simple client to see that an allmon3 instance broadcasts status
from the specified websocket port

positional arguments:

**host**
: FQDN or IP address of the allmon3 to test

**port**
: status websocket port of the allmon3 node to test

optional arguments:

**-h**, **\-\-help**
: show this help message and exit

**\-\-node** *NODE*
: Print only messages for NODE

# DESCRIPTION
**allmon3-status-client** listens to the status websocket of a
node in a running allmon3 and prints all output, moderated by
\-\-node if specified. Terminate with ^c.

The websocket ports are logged when allmon3 starts.

# BUGS
Report bugs to https://github.com/AllStarLink/Allmon3/issues

# COPYRIGHT
Copyright (C) 2023 Jason McCormick and AllStarLink
under the terms of the AGPL v3.
