import asyncio
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession, CookieJar
from argon2 import PasswordHasher

from asl_allmon.allmon3_server import ServerWS
from asl_allmon.remember import RememberStore
from asl_allmon.security import Security, SecurityException


class RememberTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RememberStore(Path(directory.name) / "credentials")

    def test_rotation_race_replay_revokes_original_family(self):
        credential, token = self.store.issue("pam", "operator", "1234", 30)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.store.inspect(token, rotate=True), range(2)))
        winner, = [entry for entry in results if entry[1]]
        self.assertEqual(winner[0], credential)
        self.assertFalse(self.store.active("pam", "operator", credential.family, 1))
        self.assertEqual(self.store.inspect(winner[1]), (None, None))

    def test_fixed_expiration_and_admin_revocation(self):
        with patch("asl_allmon.remember.time.time", return_value=123):
            credential, token = self.store.issue("local", "operator", "fingerprint", 30)
        with patch("asl_allmon.remember.time.time", return_value=credential.expires - 1):
            rotated, next_token = self.store.inspect(token, rotate=True)
            self.assertEqual(credential, rotated)
        with patch("asl_allmon.remember.time.time", return_value=credential.expires):
            self.assertEqual(self.store.inspect(next_token), (None, None))
        self.store.revoke_principal("local", "operator")
        self.assertFalse(self.store.active("local", "operator", None, 1))
        self.assertTrue(self.store.active("pam", "operator", None, 1))
        self.store.revoke_all()
        self.assertFalse(self.store.active("pam", "operator", None, 1))


class AuthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.users = Path(directory.name, "users")
        self.password = PasswordHasher(time_cost=1, memory_cost=1024).hash("test")
        self.users.write_text(f"user|pass\noperator|{self.password}\n")
        self.restrictions = Path(directory.name, "restrictions")
        self.restrictions.touch()
        self.store = RememberStore(Path(directory.name, "credentials"))
        self.config = SimpleNamespace(auth_provider="local", base_path="/", http_port=0,
                                      allow_local_http=True, remember_login=True)
        self.security = Security(self.users, self.restrictions, self.config, store=self.store)
        self.server = ServerWS(self.config, SimpleNamespace(), self.security)
        self.runner = await self.server.start_http()
        self.addAsyncCleanup(self.runner.cleanup)
        _, port = self.runner.addresses[0]
        self.client = ClientSession(base_url=f"http://127.0.0.1:{port}",
                                    cookie_jar=CookieJar(unsafe=True))
        self.addAsyncCleanup(self.client.close)
        self.origin = f"http://127.0.0.1:{port}"
        self.csrf = None
        self.secure_cookies = {}

    async def request(self, path, *, data=None, secure=False, origin=None, expected=200):
        headers = {}
        cookies = None
        if secure:
            headers.update({"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.0.2.1"})
            cookies = self.secure_cookies
        if data is not None:
            base = self.origin.replace("http:", "https:") if secure else self.origin
            headers.update({"Origin": origin or base, "X-CSRF-Token": self.csrf or ""})
        async with self.client.request("GET" if data is None else "POST", path, data=data,
                                       headers=headers, cookies=cookies) as response:
            result = await response.json()
            self.assertEqual(response.status, expected, result)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            body = result.get("SUCCESS")
            if isinstance(body, dict) and "csrf" in body:
                self.csrf = body["csrf"]
            if secure:
                for header in response.headers.getall("Set-Cookie", []):
                    self.assertNotIn("domain=", header.lower())
                for name, value in response.cookies.items():
                    self.assertTrue(value["secure"])
                    self.assertTrue(value["httponly"])
                    self.assertEqual(value["samesite"], "Lax")
                    if value["max-age"] == "0":
                        self.secure_cookies.pop(name, None)
                    else:
                        self.secure_cookies[name] = value.value
            return result

    async def test_http_csrf_cookie_and_idle(self):
        check = await self.request("/auth/check")
        self.assertFalse(check["SUCCESS"]["rememberEnabled"])
        await self.request("/login", data={"user": "operator", "pass": "test"},
                           origin="http://bad.invalid", expected=403)
        await self.request("/login", data=[("user", "operator"), ("user", "other"), ("pass", "test")],
                           expected=400)
        auth = await self.request("/login", data={"user": "operator", "pass": "test"})
        self.assertNotEqual(check["SUCCESS"]["csrf"], auth["SUCCESS"]["csrf"])
        session, = self.security.session_db.values()
        activity = session.last_activity
        await self.request("/auth/check")
        self.assertEqual(activity, session.last_activity)
        session.last_activity -= 1800
        response = await self.request("/cmd", data={"node": "1000", "cmd": "rpt nodes"}, expected=401)
        self.assertEqual(response["code"], "session_expired")

    async def test_remember_restart_rotation_and_replay(self):
        await self.request("/auth/check", secure=True)
        await self.request("/login", secure=True,
                           data={"user": "operator", "pass": "test", "remember": "true"})
        prior = self.secure_cookies["allmon3_remember"]
        self.security.session_db.clear()
        state = await self.request("/auth/check", secure=True)
        self.assertTrue(state["SUCCESS"]["canRestore"])
        await self.request("/auth/restore", secure=True, data={})
        replacement = self.secure_cookies["allmon3_remember"]
        self.assertNotEqual(prior, replacement)
        saved_session = self.secure_cookies.pop("allmon3_session")
        self.secure_cookies["allmon3_remember"] = prior
        await self.request("/auth/restore", secure=True, data={}, expected=401)
        # An unsuccessful concurrent redemption emits no Set-Cookie, and the
        # replay revokes both the rotated token and sessions derived from it.
        self.assertEqual(self.secure_cookies["allmon3_remember"], prior)
        self.secure_cookies.update(allmon3_session=saved_session, allmon3_remember=replacement)
        result = await self.request("/auth/check", secure=True)
        self.assertFalse(result["SUCCESS"]["authenticated"])

    async def test_store_failure_does_not_block_unremembered_login(self):
        self.store.path.write_text("invalid sqlite contents that are longer than a page" * 100)
        self.store.path.chmod(0o600)
        await self.request("/auth/check", secure=True)
        await self.request("/login", secure=True,
                           data={"user": "operator", "pass": "test", "remember": "true"}, expected=503)
        await self.request("/login", secure=True, data={"user": "operator", "pass": "test"})
        result = await self.request("/auth/check", secure=True)
        self.assertTrue(result["SUCCESS"]["authenticated"])

    async def test_pam_challenge_and_no_http_fallback(self):
        self.config.auth_provider = "both"
        prompt = SimpleNamespace(prompt="Code", echo=False, answer=AsyncMock(return_value=True),
                                 close=AsyncMock())
        self.server.auth.pam = SimpleNamespace(start=AsyncMock(return_value=prompt),
                                               check=AsyncMock(return_value=True))
        with patch("asl_allmon.security.pwd.getpwnam",
                   return_value=SimpleNamespace(pw_name="operator", pw_uid=1234)):
            await self.request("/auth/check")
            await self.request("/login", data={"user": "operator", "pass": "test"}, expected=401)
            self.server.auth.pam.start.assert_not_awaited()
            await self.request("/auth/check", secure=True)
            response = await self.request("/login", secure=True,
                                          data={"user": "operator", "pass": "test"}, expected=202)
            challenge = response["SUCCESS"]["challengeId"]
            self.assertFalse(self.security.session_db)
            await self.request("/auth/continue", secure=True, data={"challengeId": challenge, "answer": "123"})
            prompt.answer.assert_awaited_once_with("123")
            self.server.auth.pam.check.return_value = False
            result = await self.request("/auth/check", secure=True)
            self.assertFalse(result["SUCCESS"]["authenticated"])

    async def test_logout_cancels_inflight_pam_continuation(self):
        self.config.auth_provider = "pam"
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def answer(value):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        prompt = SimpleNamespace(prompt="Code", echo=False, answer=answer, close=AsyncMock())
        self.server.auth.pam = SimpleNamespace(start=AsyncMock(return_value=prompt))
        with patch("asl_allmon.security.pwd.getpwnam",
                   return_value=SimpleNamespace(pw_name="operator", pw_uid=1234)):
            await self.request("/auth/check", secure=True)
            response = await self.request("/login", secure=True,
                                          data={"user": "operator", "pass": "test"}, expected=202)
            challenge = response["SUCCESS"]["challengeId"]
            old_csrf = self.csrf
            self.csrf = secrets.token_urlsafe(32)
            self.secure_cookies["allmon3_csrf"] = self.csrf
            await self.request("/auth/continue", secure=True,
                               data={"challengeId": challenge, "answer": "wrong browser"}, expected=401)
            self.csrf = old_csrf
            self.secure_cookies["allmon3_csrf"] = old_csrf
            continuation = asyncio.create_task(self.request("/auth/continue", secure=True,
                                               data={"challengeId": challenge, "answer": "123"}, expected=401))
            await asyncio.wait_for(started.wait(), timeout=2)
            await self.request("/auth/logout", secure=True, data={})
            await continuation
            self.assertTrue(cancelled.is_set())
            self.assertFalse(self.security.session_db)

    async def test_local_password_change_and_invalid_restrictions(self):
        await self.request("/auth/check")
        await self.request("/login", data={"user": "operator", "pass": "test"})
        self.restrictions.write_text("operator|1000,\n")
        with self.assertRaises(SecurityException):
            self.security.reload_db()
        response = await self.request("/auth/check")
        self.assertTrue(response["SUCCESS"]["authenticated"])
        self.users.write_text(f"user|pass\noperator|{PasswordHasher(time_cost=1, memory_cost=1024).hash('new')}\n")
        response = await self.request("/auth/check")
        self.assertFalse(response["SUCCESS"]["authenticated"])
