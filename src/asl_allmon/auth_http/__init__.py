"""HTTP sessions, CSRF, PAM conversations, and remembered login."""

import asyncio
from dataclasses import dataclass
import logging
import secrets
import time

from aiohttp import web

from .. import transport
from ..pam_client import PamClient, PamUnavailable
from ..remember import TOKEN
from ..security import SecuritySession, USER

log = logging.getLogger(__name__)
CHALLENGE_LIFETIME = 120
REMEMBER_COOKIE = "allmon3_remember"
CHALLENGE_LIMIT = 64


@dataclass
class RequestContext:
    request: web.Request
    secure: bool
    ip: str
    path: str
    csrf: str | None
    session: SecuritySession | None
    remembered: str | None

    @property
    def suffix(self):
        return "" if self.secure else "_http"


@dataclass
class Challenge:
    conversation: object
    user: str
    fingerprint: str
    csrf: str
    consent: bool
    expires: float
    prompts: int = 1


def error(status, code, message):
    return web.json_response({"ERROR": message, "code": code}, status=status,
                             headers={"Cache-Control": "no-store"})


def invalid():
    return error(400, "invalid_input", "Invalid request")


def denied():
    return error(403, "denied", "Denied")


def expired():
    return error(401, "session_expired", "Sign in required")


def unavailable():
    return error(503, "unavailable", "Authentication service unavailable")


async def scalar_form(request):
    if not request.can_read_body:
        return {}
    if request.content_type not in ("application/x-www-form-urlencoded", "multipart/form-data"):
        raise ValueError("Invalid form type")
    data = await request.post()
    fields = {}
    for key, value in data.items():
        if key in fields or not isinstance(value, str) or len(value) > 4096:
            raise ValueError("Expected scalar form field")
        fields[key] = value
    return fields


class AuthHTTP:
    def __init__(self, config, security, pam=None):
        self.config = config
        self.security = security
        self.pam = pam if pam is not None else PamClient()
        self.challenges = {}
        self.inflight = {}
        self.continuing = {}
        self.attempts = {}

    def context(self, request, *, mutate=False):
        try:
            secure, origin, ip, path = transport.request_context(request, self.config)
        except web.HTTPForbidden:
            return denied()
        suffix = "" if secure else "_http"
        session = self.security.get_session(request.cookies.get("allmon3_session" + suffix), secure)
        csrf = request.cookies.get("allmon3_csrf" + suffix)
        if csrf and not TOKEN.fullmatch(csrf):
            csrf = None
        if session:
            csrf = session.csrf
        if mutate:
            if request.headers.getall("Origin", []) != [origin]:
                return denied()
            submitted = request.headers.getall("X-CSRF-Token", [])
            if (not csrf or len(submitted) != 1 or not TOKEN.fullmatch(submitted[0])
                    or not secrets.compare_digest(csrf, submitted[0])):
                return error(403, "csrf_invalid", "Invalid CSRF token")
        return RequestContext(request, secure, ip, path, csrf, session,
                              request.cookies.get(REMEMBER_COOKIE) if secure else None)

    def providers(self, ctx):
        if ctx.secure:
            return list(self.security.providers)
        if getattr(self.config, "allow_local_http", True) and "local" in self.security.providers:
            return ["local"]
        return []

    def remember_enabled(self, ctx):
        return ctx.secure and getattr(self.config, "remember_login", True)

    @staticmethod
    def cookie(response, ctx, name, value, **kwargs):
        response.set_cookie(name, value, path=ctx.path, secure=ctx.secure, httponly=True,
                            samesite="Lax", **kwargs)

    def clear_cookie(self, response, ctx, name):
        self.cookie(response, ctx, name, "", max_age=0)

    def state(self, ctx, *, session=None, rotate=False, clear_remember=False, new_remember=None):
        csrf = session.csrf if session else ctx.csrf
        if not session and (rotate or not csrf):
            csrf = secrets.token_urlsafe(32)
        remember = self.remember_enabled(ctx)
        body = {
            "authenticated": session is not None,
            "providers": self.providers(ctx),
            "principal": {"provider": session.provider, "user": session.user} if session else None,
            "csrf": csrf,
            "rememberEnabled": remember,
            "canRestore": bool(remember and not session and not clear_remember and ctx.remembered),
        }
        if remember:
            body["rememberDays"] = getattr(self.config, "remember_days", 30)
        response = web.json_response({"SUCCESS": body}, headers={"Cache-Control": "no-store"})
        if csrf != ctx.csrf or rotate:
            self.cookie(response, ctx, "allmon3_csrf" + ctx.suffix, csrf)
        if rotate:
            if session:
                self.cookie(response, ctx, "allmon3_session" + ctx.suffix, session.session_id)
            else:
                self.clear_cookie(response, ctx, "allmon3_session" + ctx.suffix)
        if new_remember:
            credential, token = new_remember
            self.cookie(response, ctx, REMEMBER_COOKIE, token,
                        max_age=max(0, credential.expires - int(time.time())))
        elif clear_remember and ctx.secure:
            self.clear_cookie(response, ctx, REMEMBER_COOKIE)
        return response

    async def check(self, request):
        ctx = self.context(request)
        if isinstance(ctx, web.Response):
            return ctx
        session = ctx.session
        if session:
            rejection = await self.authorize(ctx)
            if rejection is not None:
                self.security.destroy_session(session.session_id)
                return self.state(ctx, rotate=True)
        return self.state(ctx, session=session)

    async def current(self, ctx, provider, user, fingerprint):
        if provider not in self.providers(ctx) or fingerprint is None:
            return False
        if self.security.resolve(user) != (provider, user):
            return False
        if self.security.fingerprint(provider, user) != fingerprint:
            return False
        return provider != "pam" or await self.pam.check(user, ctx.ip)

    async def authorize(self, ctx):
        session = ctx.session
        if session is None:
            return expired()
        try:
            if not await self.current(ctx, session.provider, session.user, session.fingerprint):
                self.security.destroy_session(session.session_id)
                if session.family:
                    self.security.store.revoke_device(None, session.family)
                return denied()
            if self.security.get_session(session.session_id, ctx.secure) is None:
                return expired()
            store = self.security.store
            if session.family and not self.remember_enabled(ctx):
                self.security.destroy_session(session.session_id)
                return expired()
        except self.security.STORE_ERRORS + (PamUnavailable, TimeoutError):
            return unavailable()
        try:
            if (session.family or store.path.exists()) and not store.active(
                session.provider, session.user, session.family, session.creation
            ):
                self.security.destroy_session(session.session_id)
                return expired()
        except self.security.STORE_ERRORS:
            # Only credentials derived from persistence depend on its database.
            if session.family:
                return unavailable()
        return None

    def limit(self, ip, user):
        now = time.monotonic()
        keys = [("source", ip)]
        if user is not None:
            keys.append(("account", user.casefold()))
        for key in keys:
            count, deadline = self.attempts.get(key, (0, now + 60))
            if deadline <= now:
                count, deadline = 0, now + 60
            if count >= (20 if key[0] == "source" else 10):
                response = error(429, "throttled", "Too many authentication requests")
                response.headers["Retry-After"] = str(max(1, int(deadline - now + 1)))
                return response
            if len(self.attempts) >= 8192 and key not in self.attempts:
                self.prune_attempts(now)
                if len(self.attempts) >= 8192:
                    response = error(429, "throttled", "Too many authentication requests")
                    response.headers["Retry-After"] = "60"
                    return response
            self.attempts[key] = count + 1, deadline
        return None

    def prune_attempts(self, now):
        self.attempts = {key: value for key, value in self.attempts.items() if value[1] > now}

    @staticmethod
    def fail_login(provider, user, status=401):
        log.info("action=login provider=%s principal=%s outcome=denied", provider, user)
        return error(status, "invalid_credentials" if status == 401 else "denied", "Invalid credentials")

    async def login(self, ctx, data):
        user, password = data.get("user"), data.get("pass")
        remember = data.get("remember", "false")
        if (set(data) - {"user", "pass", "remember"} or not USER.fullmatch(user or "")
                or not password or "\x00" in password or remember not in ("true", "false")):
            return invalid()
        consent = remember == "true"
        rejected = self.limit(ctx.ip, user)
        if rejected is not None:
            return rejected
        if not self.providers(ctx) or consent and not self.remember_enabled(ctx):
            return self.fail_login(None, user, 403)
        provider, canonical = self.security.resolve(user)
        if provider not in self.providers(ctx):
            return self.fail_login(provider, canonical)
        fingerprint = self.security.fingerprint(provider, canonical)
        if provider == "local":
            if not await self.security.validate_local(canonical, password) or not await self.current(
                ctx, provider, canonical, fingerprint
            ):
                return self.fail_login(provider, canonical)
        else:
            if len(self.challenges) + len(self.inflight) >= CHALLENGE_LIMIT:
                return unavailable()
            await self.cancel_context(ctx.csrf)
            expires = time.monotonic() + CHALLENGE_LIFETIME
            result = await self.pam.start(canonical, password, ctx.ip)
            if result is False or fingerprint is None:
                if result is not True and result is not False:
                    await result.close()
                return self.fail_login(provider, canonical)
            if result is not True:
                challenge = Challenge(result, canonical, fingerprint, ctx.csrf, consent, expires)
                return await self.challenge(challenge)
            if not self.local_identity_current(provider, canonical, fingerprint):
                return self.fail_login(provider, canonical)
        await self.cancel_context(ctx.csrf)
        return self.finish_login(ctx, provider, canonical, fingerprint, consent)

    def local_identity_current(self, provider, user, fingerprint):
        return (self.security.resolve(user) == (provider, user)
                and self.security.fingerprint(provider, user) == fingerprint)

    def finish_login(self, ctx, provider, user, fingerprint, consent):
        store = self.security.store
        remembered = None
        try:
            store.revoke_device(ctx.remembered, ctx.session.family if ctx.session else None)
            if consent:
                remembered = store.issue(provider, user, fingerprint,
                                         getattr(self.config, "remember_days", 30))
        except self.security.STORE_ERRORS:
            if consent:
                return unavailable()
            log.warning("Unable to revoke prior remembered credential during sign-in")
        if ctx.session:
            self.security.destroy_session(ctx.session.session_id)
        session = self.security.create_session(
            user, provider, ctx.secure, fingerprint, remembered[0].family if remembered else None,
            issued_from_csrf=ctx.csrf,
        )
        log.info("action=login provider=%s principal=%s outcome=accepted", provider, user)
        return self.state(ctx, session=session, rotate=True, clear_remember=True, new_remember=remembered)

    async def challenge(self, challenge):
        if (len(self.challenges) >= CHALLENGE_LIMIT or challenge.expires <= time.monotonic()
                or challenge.prompts > 5):
            await challenge.conversation.close()
            return self.fail_login("pam", challenge.user)
        identifier = secrets.token_urlsafe(32)
        self.challenges[identifier] = challenge
        return web.json_response({"SUCCESS": {
            "challengeId": identifier,
            "prompt": challenge.conversation.prompt,
            "echo": challenge.conversation.echo,
        }}, status=202, headers={"Cache-Control": "no-store"})

    async def continue_login(self, ctx, fields):
        keys = set(fields)
        cancel = keys == {"challengeId", "cancel"} and fields["cancel"] == "true"
        if (not cancel and keys != {"challengeId", "answer"}) or "\x00" in fields.get("answer", ""):
            return invalid()
        if not ctx.secure:
            return denied()
        identifier = fields["challengeId"]
        challenge = self.challenges.get(identifier)
        if challenge is None or challenge.csrf != ctx.csrf:
            return expired()
        del self.challenges[identifier]
        if cancel or challenge.expires <= time.monotonic():
            await challenge.conversation.close()
            return self.state(ctx, session=ctx.session) if cancel else expired()
        self.continuing[ctx.csrf] = identifier
        try:
            async with asyncio.timeout_at(challenge.expires):
                result = await challenge.conversation.answer(fields["answer"])
        except TimeoutError:
            await challenge.conversation.close()
            return expired()
        except asyncio.CancelledError:
            await challenge.conversation.close()
            raise
        finally:
            self.continuing.pop(ctx.csrf, None)
        if result is False:
            return self.fail_login("pam", challenge.user)
        if result is not True:
            challenge.conversation = result
            challenge.prompts += 1
            return await self.challenge(challenge)
        if not self.local_identity_current("pam", challenge.user, challenge.fingerprint):
            return self.fail_login("pam", challenge.user)
        return self.finish_login(ctx, "pam", challenge.user, challenge.fingerprint, challenge.consent)

    async def restore(self, ctx, fields):
        if fields:
            return invalid()
        if not self.remember_enabled(ctx):
            return denied()
        if ctx.session is not None:
            rejection = await self.authorize(ctx)
            if rejection is None:
                return self.state(ctx, session=ctx.session)
            if rejection.status not in (401, 403):
                return rejection
        rejected = self.limit(ctx.ip, None)
        if rejected is not None:
            return rejected
        store = self.security.store
        credential, _ = store.inspect(ctx.remembered)
        if not credential:
            return expired()
        if not await self.current(ctx, credential.provider, credential.user, credential.fingerprint):
            store.revoke_device(ctx.remembered)
            return denied()
        if not self.local_identity_current(credential.provider, credential.user, credential.fingerprint):
            store.revoke_device(ctx.remembered)
            return denied()
        credential, token = store.inspect(ctx.remembered, rotate=True)
        if not credential:
            return expired()
        if ctx.session:
            self.security.destroy_session(ctx.session.session_id)
        session = self.security.create_session(
            credential.user, credential.provider, True, credential.fingerprint, credential.family,
            issued_from_csrf=ctx.csrf,
        )
        log.info("action=restore provider=%s principal=%s outcome=accepted", credential.provider, credential.user)
        return self.state(ctx, session=session, rotate=True, new_remember=(credential, token))

    async def logout(self, ctx, fields):
        if fields:
            return invalid()
        await self.cancel_inflight(ctx.csrf)
        await self.cancel_context(ctx.csrf)
        sessions = {session.session_id: session for session in self.security.session_db.values()
                    if session.secure == ctx.secure and session.issued_from_csrf == ctx.csrf}
        if ctx.session:
            sessions[ctx.session.session_id] = ctx.session
        for session_id in sessions:
            self.security.destroy_session(session_id)
        try:
            self.security.store.revoke_devices(
                ctx.remembered, {session.family for session in sessions.values() if session.family}
            )
        except self.security.STORE_ERRORS:
            log.warning("action=logout outcome=unavailable")
            response = unavailable()
            self.clear_cookie(response, ctx, "allmon3_session" + ctx.suffix)
            if ctx.secure:
                self.clear_cookie(response, ctx, REMEMBER_COOKIE)
            return response
        return self.state(ctx, rotate=True, clear_remember=True)

    async def revoke_all(self, ctx, fields):
        if fields:
            return invalid()
        rejection = await self.authorize(ctx)
        if rejection is not None:
            return rejection
        session = ctx.session
        await self.cancel_inflight(ctx.csrf)
        self.security.revoke_sessions(session.provider, session.user)
        self.security.store.revoke_principal(session.provider, session.user)
        await self.cancel_context(ctx.csrf)
        log.info("action=revoke_all provider=%s principal=%s outcome=accepted", session.provider, session.user)
        return self.state(ctx, rotate=True, clear_remember=True)

    async def mutate(self, request, action):
        ctx = self.context(request, mutate=True)
        if isinstance(ctx, web.Response):
            return ctx
        try:
            async with asyncio.timeout(30):
                fields = await scalar_form(request)
            if (action == self.continue_login and ctx.secure and set(fields) == {"challengeId", "cancel"}
                    and fields["cancel"] == "true" and self.continuing.get(ctx.csrf) == fields["challengeId"]):
                await self.cancel_inflight(ctx.csrf)
                return self.state(ctx, session=ctx.session)
            if action in (self.login, self.restore, self.continue_login):
                return await self.run_identity_change(ctx, fields, action)
            return await action(ctx, fields)
        except (ValueError, AssertionError, UnicodeError, web.HTTPBadRequest, web.HTTPRequestEntityTooLarge):
            return invalid()
        except self.security.STORE_ERRORS + (PamUnavailable, TimeoutError):
            log.warning("action=%s outcome=unavailable", action.__name__)
            return unavailable()

    async def run_identity_change(self, ctx, fields, action):
        if ctx.csrf in self.inflight:
            return denied()
        if len(self.inflight) >= 128:
            return unavailable()
        task = asyncio.create_task(action(ctx, fields))
        self.inflight[ctx.csrf] = task
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return expired()
        finally:
            self.inflight.pop(ctx.csrf, None)

    async def cancel_inflight(self, csrf):
        task = self.inflight.get(csrf)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def cancel_context(self, csrf):
        await self.cancel_challenges(lambda challenge: challenge.csrf == csrf)

    async def cancel_challenges(self, matches):
        for key, challenge in tuple(self.challenges.items()):
            if matches(challenge) and self.challenges.pop(key, None):
                await challenge.conversation.close()

    async def expire(self):
        now = time.monotonic()
        self.prune_attempts(now)
        await self.cancel_challenges(lambda challenge: challenge.expires <= now)

    async def close(self):
        await self.cancel_challenges(lambda challenge: True)
