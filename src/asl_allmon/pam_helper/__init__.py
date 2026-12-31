"""Privileged, single-connection PAM worker for the Allmon3 service."""

import ctypes
import grp
import ipaddress
import json
import os
import pwd
import signal
import socket
import struct

from asl_allmon.pam_client import CHECK_TIMEOUT, LOGIN_TIMEOUT, MAX_FRAME, MAX_PROMPTS

PAM_SUCCESS = 0
PAM_CONV_ERR = 19
PAM_PROMPT_ECHO_OFF = 1
PAM_PROMPT_ECHO_ON = 2
PAM_ERROR_MSG = 3
PAM_TEXT_INFO = 4
PAM_USER = 2
PAM_RHOST = 4
PAM_SILENT = 0x8000
PAM_DISALLOW_NULL_AUTHTOK = 0x0001
PAM_INFRASTRUCTURE_ERRORS = {1, 2, 3, 4, 5, 26}


class _Message(ctypes.Structure):
    _fields_ = [("style", ctypes.c_int), ("text", ctypes.c_char_p)]


class _Response(ctypes.Structure):
    _fields_ = [("answer", ctypes.c_void_p), ("code", ctypes.c_int)]


_ConversationCallback = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(ctypes.POINTER(_Message)),
    ctypes.POINTER(ctypes.POINTER(_Response)),
    ctypes.c_void_p,
)


class _Conversation(ctypes.Structure):
    _fields_ = [("callback", _ConversationCallback), ("context", ctypes.c_void_p)]


def _bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


_libpam = ctypes.CDLL("libpam.so.0")
_libc = ctypes.CDLL(None)
_calloc = _bind(_libc, "calloc", ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t)
_strdup = _bind(_libc, "strdup", ctypes.c_void_p, ctypes.c_char_p)
_free = _bind(_libc, "free", None, ctypes.c_void_p)
_pam_start = _bind(
    _libpam, "pam_start", ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p,
    ctypes.POINTER(_Conversation), ctypes.POINTER(ctypes.c_void_p),
)
_pam_end = _bind(_libpam, "pam_end", ctypes.c_int, ctypes.c_void_p, ctypes.c_int)
_pam_set_item = _bind(
    _libpam, "pam_set_item", ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p,
)
_pam_get_item = _bind(
    _libpam, "pam_get_item", ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
    ctypes.POINTER(ctypes.c_void_p),
)
_pam_authenticate = _bind(
    _libpam, "pam_authenticate", ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
)
_pam_acct_mgmt = _bind(
    _libpam, "pam_acct_mgmt", ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
)


class _Rejected(Exception):
    pass


def _eligible(user):
    try:
        account = pwd.getpwnam(user)
        group = grp.getgrnam("asl-web-ui")
    except KeyError:
        return False
    return (
        account.pw_name == user
        and account.pw_uid != 0
        and group.gr_gid in os.getgrouplist(account.pw_name, account.pw_gid)
    )


def _pam(user, remote_addr, authenticate, respond):
    conversation_failed = False

    @_ConversationCallback
    def conversation(count, messages, output, _context):
        nonlocal conversation_failed
        if not 0 < count <= 32:
            conversation_failed = True
            return PAM_CONV_ERR
        allocation = _calloc(count, ctypes.sizeof(_Response))
        if not allocation:
            conversation_failed = True
            return PAM_CONV_ERR
        responses = ctypes.cast(allocation, ctypes.POINTER(_Response))
        try:
            for index in range(count):
                message = messages[index].contents
                if message.style in (PAM_ERROR_MSG, PAM_TEXT_INFO):
                    continue
                if message.style not in (PAM_PROMPT_ECHO_ON, PAM_PROMPT_ECHO_OFF):
                    raise _Rejected
                prompt = (message.text or b"")[:1024].decode("utf-8", errors="replace")
                answer = respond(prompt, message.style == PAM_PROMPT_ECHO_ON)
                responses[index].answer = _strdup(answer.encode("utf-8"))
                if not responses[index].answer:
                    raise _Rejected
        except Exception:
            conversation_failed = True
            for index in range(count):
                _free(responses[index].answer)
            _free(allocation)
            return PAM_CONV_ERR
        output[0] = responses
        return PAM_SUCCESS

    configuration = _Conversation(conversation, None)
    handle = ctypes.c_void_p()
    encoded_user = user.encode("utf-8")
    status = _pam_start(b"allmon3", encoded_user, ctypes.byref(configuration), ctypes.byref(handle))
    if status != PAM_SUCCESS:
        return status
    try:
        if remote_addr:
            status = _pam_set_item(handle, PAM_RHOST, remote_addr.encode("ascii"))
        if status == PAM_SUCCESS and authenticate:
            status = _pam_authenticate(handle, PAM_DISALLOW_NULL_AUTHTOK)
        if status == PAM_SUCCESS and not conversation_failed:
            flags = PAM_DISALLOW_NULL_AUTHTOK if authenticate else PAM_SILENT
            status = _pam_acct_mgmt(handle, flags)
        if conversation_failed:
            status = PAM_CONV_ERR
        if status == PAM_SUCCESS:
            pam_user = ctypes.c_void_p()
            status = _pam_get_item(handle, PAM_USER, ctypes.byref(pam_user))
            if status == PAM_SUCCESS and ctypes.cast(pam_user, ctypes.c_char_p).value != encoded_user:
                status = PAM_CONV_ERR
    finally:
        _pam_end(handle, status)
    return status


def _read(reader):
    frame = reader.readline(MAX_FRAME + 1)
    if len(frame) > MAX_FRAME or not frame.endswith(b"\n"):
        raise _Rejected
    value = json.loads(frame.decode("utf-8"))
    if not isinstance(value, dict):
        raise _Rejected
    return value


def _write(writer, **response):
    writer.write(json.dumps(response).encode("ascii") + b"\n")
    writer.flush()


def _field(message, name, limit, allow_empty=False):
    value = message.get(name)
    if (
        not isinstance(value, str)
        or len(value.encode("utf-8")) > limit
        or "\0" in value
        or (not value and not allow_empty)
    ):
        raise _Rejected
    return value


def _serve(reader, writer, account_deadline=None):
    request = _read(reader)
    operation = request.get("op")
    if operation not in ("login", "check"):
        raise _Rejected
    if operation == "check" and account_deadline is not None:
        account_deadline(CHECK_TIMEOUT)
    user = _field(request, "user", 256)
    remote_addr = _field(request, "remote_addr", 256, allow_empty=True)
    if remote_addr:
        remote_addr = str(ipaddress.ip_address(remote_addr))
    if not _eligible(user):
        return "denied"
    authenticate = operation == "login"
    password = _field(request, "password", 4096, allow_empty=True) if authenticate else None
    prompts = 0

    def respond(prompt, echo):
        nonlocal password, prompts
        if not authenticate or prompts >= MAX_PROMPTS:
            raise _Rejected
        prompts += 1
        if not echo and password is not None:
            answer, password = password, None
            return answer
        _write(writer, status="prompt", prompt=prompt, echo=echo)
        return _field(_read(reader), "answer", 4096, allow_empty=True)

    result = _pam(user, remote_addr, authenticate, respond)
    if result in PAM_INFRASTRUCTURE_ERRORS:
        return "unavailable"
    return "ok" if result == PAM_SUCCESS and _eligible(user) else "denied"


def _verified_peer(connection):
    peer = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _, uid, _ = struct.unpack("3i", peer)
    expected_uid = pwd.getpwnam("allmon3").pw_uid
    return expected_uid != 0 and uid == expected_uid


def main():
    # The default SIGALRM action bounds even PAM modules blocked inside native code.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(LOGIN_TIMEOUT)
    if os.geteuid() != 0 or not os.path.isfile("/etc/pam.d/allmon3"):
        return
    with socket.socket(fileno=os.dup(0)) as connection:
        try:
            if not _verified_peer(connection):
                return
            with connection.makefile("rb") as reader, connection.makefile("wb") as writer:
                try:
                    status = _serve(reader, writer, signal.alarm)
                except (_Rejected, ValueError):
                    status = "denied"
                except OSError:
                    status = "unavailable"
                _write(writer, status=status)
        except (KeyError, OSError):
            return
