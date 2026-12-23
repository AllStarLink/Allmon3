#!/usr/bin/python3
#
# Copyright(C) @@COPYDATE@@ AllStarLink
# Allmon3 and all components are Licensed under the AGPLv3
# see https://raw.githubusercontent.com/AllStarLink/Allmon3/develop/LICENSE
#

import csv
import logging
import re
import uuid
import time
import argon2

_BUILD_ID = "@@HEAD-DEVELOP@@"
log = logging.getLogger(__name__)

class Security:
    """ Allmon3 Security Subsystem """

    session_db = None
    userdb = None
    user_file = None
    SESSION_IDLE_TIMEOUT = 60 * 60

    def __init__(self, user_file, user_restrictions):
        self.session_db = dict()
        self.user_file = user_file
        self.user_restrictions = user_restrictions
        self.__load_db()

    def __load_db(self):
        userdb = {}
        restricted_users = []
        restrictdb = []
        with open(self.user_file, newline="") as uf:
            users = csv.DictReader(uf, delimiter="|")
            for row in users:
                userdb[row["user"]] = row["pass"]

        with open(self.user_restrictions, newline="") as rf:
            restrictions = csv.DictReader(rf, delimiter="|", fieldnames=["user","rs"])
            for row in restrictions:
                if row['user'][:1] == "#":
                    continue
                u = row["user"].strip()
                restricted_users.append(u)
                for n in re.split(r",", row['rs']):
                    n = n.strip()
                    log.debug("adding %s:%s", u, n)
                    restrictdb.append(f"{u}{n}")

        self.userdb = userdb
        self.restricted_users = restricted_users
        self.restrictdb = restrictdb
        if not userdb:
            log.warning("no entries in %s, ensure it has headers and at least one entry", self.user_file)
        else:
            log.info("loaded %s entries from %s", len(userdb), self.user_file)
        log.info("loaded %s entries from %s", len(restrictdb), self.user_restrictions)

    def reload_db(self):
        self.__load_db()
        self.session_db.clear()

    def validate(self, user, passwd):
        if not isinstance(user, str) or not isinstance(passwd, str):
            return False
        try:
            if user == "user":
                log.debug("User passed as 'user'; auto-reject")
                return False

            if user in self.userdb:
                ph = argon2.PasswordHasher(type=argon2.Type.ID)
                ph.verify(self.userdb[user], passwd)
                return True

            return False

        except argon2.exceptions.VerifyMismatchError:
            return False

    def create_session(self, ipaddr, user):
        ss = SecuritySession(ipaddr, user)
        self.session_db.update({ ss.session_id : ss })
        return ss.session_id

    def refresh_session(self, session_id):
        if not isinstance(session_id, str):
            return None
        session = self.session_db.get(session_id)
        if session is None:
            return None
        now = time.monotonic()
        if now - session.last_activity >= self.SESSION_IDLE_TIMEOUT:
            self.destroy_session(session_id)
            return None
        session.last_activity = now
        return session

    def expire_sessions(self):
        now = time.monotonic()
        expired = [
            session_id for session_id, session in self.session_db.items()
            if now - session.last_activity >= self.SESSION_IDLE_TIMEOUT
        ]
        for session_id in expired:
            self.destroy_session(session_id)
        return len(expired)

    def destroy_session(self, session_id):
        return isinstance(session_id, str) and self.session_db.pop(session_id, None) is not None

class SecuritySession:
    """ Basically a stuct """
    def __init__(self, ipaddr, user):
        self.ipaddr = ipaddr
        self.user = user
        self.session_id = str(uuid.uuid4())
        self.creation = int(time.time())
        self.last_activity = time.monotonic()

class SecurityException(Exception):
    """ Exceptions for the Security class """
