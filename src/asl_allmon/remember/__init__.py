"""Private SQLite storage for rotating remembered credentials."""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

DEFAULT_PATH = "/var/lib/allmon3/remember.sqlite3"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


@dataclass(frozen=True)
class Credential:
    family: str
    provider: str
    user: str
    fingerprint: str
    expires: int


class RememberStore:
    def __init__(self, path=DEFAULT_PATH):
        self.path = Path(path)

    @contextmanager
    def transaction(self):
        # The service manager owns creation of the directory. Refuse unsafe
        # locations before SQLite can create a database or its rollback journal.
        directory = self.path.parent.stat()
        if directory.st_uid != os.geteuid() or stat.S_IMODE(directory.st_mode) & 0o077:
            raise PermissionError("Remembered login requires a service-private directory")
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                raise PermissionError("Remembered login requires a service-private database")
        finally:
            os.close(fd)

        conn = sqlite3.connect(self.path, timeout=0.25)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    conn.execute("""CREATE TABLE families (
                        selector TEXT PRIMARY KEY, family TEXT UNIQUE NOT NULL,
                        provider TEXT NOT NULL, principal TEXT NOT NULL,
                        fingerprint TEXT NOT NULL, issued INTEGER NOT NULL,
                        expires INTEGER NOT NULL, digest BLOB NOT NULL,
                        revoked INTEGER NOT NULL DEFAULT 0
                    )""")
                    conn.execute("""CREATE TABLE consumed (
                        selector TEXT NOT NULL, digest BLOB NOT NULL,
                        PRIMARY KEY (selector, digest),
                        FOREIGN KEY (selector) REFERENCES families(selector) ON DELETE CASCADE
                    )""")
                    conn.execute("""CREATE TABLE revocations (
                        provider TEXT NOT NULL, principal TEXT NOT NULL, stamp INTEGER NOT NULL,
                        PRIMARY KEY (provider, principal)
                    )""")
                if version <= 1:
                    conn.execute("""CREATE TABLE reset (
                        id INTEGER PRIMARY KEY CHECK (id = 1), stamp INTEGER NOT NULL
                    )""")
                    conn.execute("PRAGMA user_version = 2")
                elif version != 2:
                    raise sqlite3.DatabaseError("Unsupported remembered login database version")
                yield conn
        finally:
            conn.close()

    @staticmethod
    def parts(token):
        selector, _, validator = (token or "").partition(".")
        if TOKEN.fullmatch(selector) and TOKEN.fullmatch(validator):
            return selector, hashlib.sha256(validator.encode("ascii")).digest()
        return None

    @staticmethod
    def purge(conn, now):
        conn.execute("DELETE FROM consumed WHERE selector IN (SELECT selector FROM families WHERE expires <= ?)", (now,))
        conn.execute("DELETE FROM families WHERE expires <= ?", (now,))

    def issue(self, provider, user, fingerprint, days):
        selector, validator, family = (secrets.token_urlsafe(32) for _ in range(3))
        now = int(time.time())
        expires = now + days * 86400
        with self.transaction() as conn:
            self.purge(conn, now)
            conn.execute(
                "INSERT INTO families VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (selector, family, provider, user, fingerprint, now, expires,
                 self.parts(f"{selector}.{validator}")[1]),
            )
        return Credential(family, provider, user, fingerprint, expires), f"{selector}.{validator}"

    def inspect(self, token, *, rotate=False):
        parts = self.parts(token)
        if parts is None:
            return None, None
        selector, digest = parts
        with self.transaction() as conn:
            self.purge(conn, int(time.time()))
            row = conn.execute(
                "SELECT family, provider, principal, fingerprint, expires, digest, revoked "
                "FROM families WHERE selector = ?", (selector,),
            ).fetchone()
            if not row or row[6]:
                return None, None
            credential = Credential(*row[:5])
            if hmac.compare_digest(digest, row[5]):
                if not rotate:
                    return credential, None
                validator = secrets.token_urlsafe(32)
                replacement = f"{selector}.{validator}"
                conn.execute("INSERT INTO consumed VALUES (?, ?)", (selector, digest))
                conn.execute(
                    "UPDATE families SET digest = ? WHERE selector = ?",
                    (self.parts(replacement)[1], selector),
                )
                return credential, replacement
            if any(hmac.compare_digest(digest, old_digest) for old_digest, in conn.execute(
                "SELECT digest FROM consumed WHERE selector = ?", (selector,),
            )):
                if rotate:
                    conn.execute("UPDATE families SET revoked = 1 WHERE selector = ?", (selector,))
                else:
                    # Return the identity so the redemption path can detect replay
                    # inside the same transaction it uses for rotation.
                    return credential, None
        return None, None

    def revoke_device(self, token, family=None):
        self.revoke_devices(token, {family} if family is not None else set())

    def revoke_devices(self, token, families):
        if not families and self.parts(token) is None:
            return
        with self.transaction() as conn:
            conn.executemany("UPDATE families SET revoked = 1 WHERE family = ?",
                             ((family,) for family in families))
            parts = self.parts(token)
            if parts is None:
                return
            selector, digest = parts
            current = conn.execute("SELECT digest FROM families WHERE selector = ?", (selector,)).fetchone()
            if current and (hmac.compare_digest(digest, current[0]) or any(
                hmac.compare_digest(digest, old_digest) for old_digest, in conn.execute(
                    "SELECT digest FROM consumed WHERE selector = ?", (selector,),
                )
            )):
                conn.execute("UPDATE families SET revoked = 1 WHERE selector = ?", (selector,))

    def revoke_principal(self, provider, user):
        with self.transaction() as conn:
            conn.execute(
                "UPDATE families SET revoked = 1 WHERE provider = ? AND principal = ?", (provider, user),
            )
            conn.execute(
                "INSERT OR REPLACE INTO revocations VALUES (?, ?, ?)", (provider, user, time.time_ns()),
            )

    def revoke_all(self):
        with self.transaction() as conn:
            conn.execute("UPDATE families SET revoked = 1")
            conn.execute("INSERT OR REPLACE INTO reset VALUES (1, ?)", (time.time_ns(),))

    def active(self, provider, user, family, created):
        with self.transaction() as conn:
            reset = conn.execute("SELECT stamp FROM reset WHERE id = 1").fetchone()
            if reset and created <= reset[0]:
                return False
            revoked = conn.execute(
                "SELECT stamp FROM revocations WHERE provider = ? AND principal = ?", (provider, user),
            ).fetchone()
            if revoked and created <= revoked[0]:
                return False
            if family is None:
                return True
            return conn.execute(
                "SELECT 1 FROM families WHERE family = ? AND revoked = 0 AND expires > ?",
                (family, int(time.time())),
            ).fetchone() is not None

    def reconcile(self, providers, fingerprints):
        with self.transaction() as conn:
            self.purge(conn, int(time.time()))
            for family, provider, user, fingerprint in conn.execute(
                "SELECT family, provider, principal, fingerprint FROM families WHERE revoked = 0"
            ).fetchall():
                if provider not in providers or (provider == "local" and fingerprints.get(user) != fingerprint):
                    conn.execute("UPDATE families SET revoked = 1 WHERE family = ?", (family,))
