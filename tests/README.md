# Python compatibility testing

Run the complete suite from the repository root with local socket access.

```sh
PYTHONPATH=src python3 -B -m unittest discover -s tests
```

The availability tests use real loopback HTTP, WebSocket, and synthetic AMI
servers. They cover client disconnects, shared saturation across listeners,
recovery after AMI failure, and capacity held through timed-out AMI cleanup.
They never connect to a radio system.

## Retiring Debian 12 Bookworm support

Search for `BOOKWORM_COMPAT` in src, frontend and tests. Follow the removal
notes, delete the Bookworm requirements file and this section, then run the
suite on the oldest supported Debian release. Keep the disconnect and capacity
tests because they cover all releases.

For Bookworm compatibility, create an isolated Python 3.11 environment and
install tests/requirements-bookworm.txt. Run the same command using that
environment's Python. These upstream versions exercise the older APIs and
disconnect behavior but do not replace testing Debian's patched packages on
a complete Bookworm installation.

Validated during this change with Python 3.11.16 and the Bookworm compatibility
requirements, and Debian Trixie's Python 3.13.5, aiohttp 3.11.16, and websockets
15.0.1. All 81 tests passed in each environment.
