#!/usr/bin/python3
#
# Copyright(C) 2023-2026 AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
from itertools import islice
import logging
import re
import time

import aiohttp

_BUILD_ID = "1.99.1"
log = logging.getLogger(__name__)

PHONEBOOK = "https://api.allstarlink.org/v1/directory/phonebook"
CACHE_SECONDS = 60 * 60
BATCH_SIZE = 100
LOOKUP_TIMEOUT = 2
RETRY_SECONDS = 60
REQUEST_INTERVAL = 2.1  # Stay below the phonebook's 30 requests/minute per IP.


class ASLNodeDB:
    """Shared, nonblocking phonebook for all status streams."""

    def __init__(self):
        self._cache = {}
        self._pending = {}
        self._ready = asyncio.Event()
        self._overrides = {}
        self._next_request = 0
        self._retry_at = 0

    def configure(self, overrides):
        # Retain unexpired public records across configuration reloads.
        self._overrides = overrides
        self._pending.clear()
        self._ready.clear()

    def description(self, name):
        """Return immediately. A later status poll picks up newly resolved names."""
        if name in self._overrides:
            return self._overrides[name]
        if not re.fullmatch(r"[1-9][0-9]{3,9}", name) or re.fullmatch(r"3[0-9]{6}", name):
            return None
        node = int(name)
        if not 2000 <= node <= 0xffffffff:
            return None
        record = self._cache.get(node)
        now = time.monotonic()
        if record and now < record[0]:
            return record[1]
        self._cache.pop(node, None)
        if now < self._retry_at:
            return "Temporarily cannot resolve"
        # Keep in-flight numbers pending so concurrent polls cannot duplicate them.
        self._pending[node] = None
        self._ready.set()
        return "Resolving..."

    async def _lookup(self, session, nodes):
        async with session.post(PHONEBOOK, json={"nodes": nodes}, allow_redirects=False) as response:
            if response.status == 404:
                # One inactive node rejects the entire batch. Leave the rest queued.
                error = await response.json()
                for node in nodes:
                    if isinstance(error, dict) and error.get("detail") == f"Node {node} not found":
                        return {node: None}
                raise ValueError("Unexpected phonebook 404")
            if response.status != 200:
                raise ValueError(f"Phonebook HTTP {response.status}")
            rows = await response.json()

        if not isinstance(rows, list) or len(rows) != len(nodes):
            raise ValueError("Incomplete phonebook response")
        results = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid phonebook entry")
            node = row.get("node")
            fields = (row.get("callsign"), row.get("frequency"), row.get("location"))
            if (type(node) is not int or node not in nodes or node in results
                    or not isinstance(fields[0], str)
                    or any(value is not None and not isinstance(value, str) for value in fields)):
                raise ValueError("Invalid phonebook fields")
            results[node] = " ".join(value.strip() for value in fields if value and value.strip())
        return results

    async def db_updater(self):
        headers = {"User-Agent": f"Allmon3/{_BUILD_ID}"}
        async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=LOOKUP_TIMEOUT)) as session:
            while True:
                try:
                    await asyncio.wait_for(self._ready.wait(), timeout=CACHE_SECONDS)
                except asyncio.TimeoutError:
                    pass
                now = time.monotonic()
                # Entries are inserted in expiry order, including negative results.
                while self._cache:
                    first = next(iter(self._cache))
                    if self._cache[first][0] > now:
                        break
                    del self._cache[first]
                if not self._pending:
                    self._ready.clear()
                    continue

                await asyncio.sleep(max(0, self._next_request - now))
                nodes = list(islice(self._pending, BATCH_SIZE))
                self._next_request = time.monotonic() + REQUEST_INTERVAL
                try:
                    results = await self._lookup(session, nodes)
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
                    log.warning("Phonebook lookup failed (%s). Retrying in %ds if needed.",
                                str(error) or type(error).__name__, RETRY_SECONDS)
                    # Retry only nodes that appear again, without flooding an offline service.
                    self._pending.clear()
                    self._retry_at = time.monotonic() + RETRY_SECONDS
                else:
                    expires = time.monotonic() + CACHE_SECONDS
                    for node, description in results.items():
                        del self._pending[node]
                        self._cache[node] = (expires, description)
                if not self._pending:
                    self._ready.clear()
