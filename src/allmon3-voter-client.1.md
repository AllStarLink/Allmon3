% allmon3-voter-client(1) allmon3-voter-client @@HEAD-DEVELOP@@
% Jason McCormick
% May 2023

# NAME
allmon3-voter-client - Monitor the output of an allmon3 voter websocket

# SYNOPSIS
usage: allmon3-voter-client [-h] host port

Simple client to see that an allmon3 instance broadcasts voter status
from the specified websocket port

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
allmon3 and prints all the voter status messages it broadcasts.
Terminate with ^c.

The websocket ports are logged when allmon3 starts.

# BUGS
Report bugs to https://github.com/AllStarLink/Allmon3/issues

# COPYRIGHT
Copyright (C) 2023 Jason McCormick and AllStarLink
under the terms of the AGPL v3.
