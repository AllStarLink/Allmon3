#!/usr/bin/python3
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import asyncio
import csv
from dataclasses import dataclass, field
import hashlib
import logging
import pwd
import re
import secrets
import sqlite3
import time

import argon2

from ..remember import RememberStore

_BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)
USER = re.compile(r"(?!#)[^\s\x00-\x1f\x7f|,]{1,128}")


@dataclass
class SecuritySession:
    user: str
    provider: str
    secure: bool
    fingerprint: str
    family: str | None
    issued_from_csrf: str | None = None
    session_id: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    creation: int = field(default_factory=lambda: time.time_ns())
    started: float = field(default_factory=lambda: time.monotonic())
    last_activity: float = field(default_factory=lambda: time.monotonic())


class SecurityException(ValueError):
    """Invalid identity configuration."""


class Security:
    SESSION_IDLE_TIMEOUT = 30 * 60
    SESSION_MAX_TIMEOUT = 8 * 3600
    STORE_ERRORS = (OSError, sqlite3.Error)

    def __init__(self, user_file, user_restrictions, config=None, *, store=None):
        self.session_db = {}
        self.user_file = user_file
        self.user_restrictions = user_restrictions
        self.config = config
        self.store = store if store is not None else RememberStore()
        self.password_hasher = argon2.PasswordHasher(type=argon2.Type.ID)
        self.dummy_password = self.password_hasher.hash(secrets.token_urlsafe(32))
        self.password_workers = asyncio.Semaphore(2)
        self.reload_db(config)

    @property
    def providers(self):
        provider = getattr(self.config, "auth_provider", "local")
        return ("pam", "local") if provider == "both" else (provider,)

    def reload_db(self, config=None):
        candidate = config if config is not None else self.config
        user_path = getattr(candidate, "user_table", self.user_file)
        restriction_path = getattr(candidate, "restrictions_table", self.user_restrictions)
        provider = getattr(candidate, "auth_provider", "local")
        userdb = self.load_local_users(user_path) if provider != "pam" else {}

        restrictions = {}
        with open(restriction_path) as entries:
            for line, entry in enumerate(entries, 1):
                entry = entry.strip()
                if not entry or entry.startswith("#"):
                    continue
                user, delimiter, nodes = entry.partition("|")
                user = user.strip()
                ids = [node.strip() for node in nodes.split(",")]
                if (not delimiter or not USER.fullmatch(user) or user in restrictions
                        or not all(re.fullmatch(r"[0-9]{1,10}", node) and int(node) > 0 for node in ids)):
                    raise SecurityException(f"Invalid restrictions entry at line {line}")
                restrictions[user] = frozenset(map(int, ids))

        if provider == "both":
            for user in userdb:
                try:
                    pwd.getpwnam(user)
                except KeyError:
                    continue
                except OSError:
                    log.warning("System identity lookup unavailable during user reconciliation")
                    break
                log.warning("Local account %r is shadowed by an existing system identity", user)

        self.config = candidate
        self.user_file = user_path
        self.user_restrictions = restriction_path
        self.userdb = userdb
        self.restrictions = restrictions
        self.session_db.clear()
        # Reconcile existing databases even when remembered login is disabled.
        if self.store.path.exists():
            try:
                self.store.reconcile(
                    self.providers if getattr(candidate, "remember_login", True) else (),
                    {user: self.fingerprint("local", user) for user in userdb},
                )
            except self.STORE_ERRORS:
                log.warning("Remembered credential reconciliation unavailable")

    @staticmethod
    def load_local_users(path):
        userdb = {}
        with open(path, newline="") as users:
            for line, row in enumerate(csv.reader(users, delimiter="|", strict=True), 1):
                if line == 1 and row == ["user", "pass"]:
                    continue
                if len(row) != 2 or not USER.fullmatch(row[0]) or row[0] in userdb or row[0] == "user":
                    raise SecurityException(f"Invalid users entry at line {line}")
                userdb[row[0]] = row[1]
        return userdb

    def resolve(self, user):
        if "pam" in self.providers:
            try:
                identity = pwd.getpwnam(user)
            except KeyError:
                return ("local", user) if "local" in self.providers else (None, user)
            return "pam", identity.pw_name
        return "local", user

    def current_local_users(self):
        try:
            return self.load_local_users(self.user_file)
        except (SecurityException, csv.Error, UnicodeError) as exc:
            raise OSError("Invalid local identity database") from exc

    def fingerprint(self, provider, user):
        if provider == "local":
            record = self.current_local_users().get(user)
            return hashlib.sha256(record.encode()).hexdigest() if record is not None else None
        if provider == "pam":
            try:
                identity = pwd.getpwnam(user)
            except KeyError:
                return None
            return str(identity.pw_uid) if identity.pw_uid != 0 else None
        return None

    def allowed(self, user, node):
        return user not in self.restrictions or node in self.restrictions[user]

    def validate(self, user, password):
        record = self.current_local_users().get(user)
        try:
            return self.password_hasher.verify(record or self.dummy_password, password) and bool(record)
        except (argon2.exceptions.VerificationError, argon2.exceptions.InvalidHashError):
            return False

    async def validate_local(self, user, password):
        # Hold the worker slot through the native password verification even
        # if the HTTP peer disconnects and its coroutine is cancelled.
        async with self.password_workers:
            task = asyncio.create_task(asyncio.to_thread(self.validate, user, password))
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise

    def create_session(self, user, provider, secure, fingerprint, family=None, *, issued_from_csrf=None):
        session = SecuritySession(user, provider, secure, fingerprint, family, issued_from_csrf)
        self.session_db[session.session_id] = session
        return session

    def get_session(self, session_id, secure):
        session = self.session_db.get(session_id)
        if session is None or session.secure != secure:
            return None
        if self.expired(session, time.monotonic()):
            self.destroy_session(session_id)
            return None
        return session

    def expired(self, session, now):
        return (now - session.last_activity >= getattr(self.config, "session_idle", self.SESSION_IDLE_TIMEOUT)
                or now - session.started >= getattr(self.config, "session_max", self.SESSION_MAX_TIMEOUT))

    def expire_sessions(self):
        now = time.monotonic()
        expired = [key for key, session in self.session_db.items() if self.expired(session, now)]
        for key in expired:
            self.destroy_session(key)
        return len(expired)

    def destroy_session(self, session_id):
        return self.session_db.pop(session_id, None) is not None

    def revoke_sessions(self, provider, user):
        for key, session in list(self.session_db.items()):
            if (session.provider, session.user) == (provider, user):
                self.destroy_session(key)
