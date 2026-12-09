"""KwikMart Maintenance SDK: v1 bounded, noninteractive diagnostic RPC."""
from __future__ import annotations

import json
import re
import selectors
import subprocess
import time
import uuid
from typing import Callable

MAX_REQUEST = 4096
MAX_REPLY = 16384
COMPONENTS = frozenset({"app", "inventory-worker", "pos-sync"})
STATES = frozenset({"running", "stopped", "degraded", "unknown"})


class ProtocolError(ValueError):
    pass


def encode(value: dict, limit: int) -> bytes:
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()
    if len(raw) >= limit:
        raise ProtocolError("message too large")
    return raw + b"\n"


def decode(raw: bytes, limit: int) -> dict:
    if len(raw) > limit or not raw.endswith(b"\n") or b"\n" in raw[:-1]:
        raise ProtocolError("expected one bounded JSON line")

    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ProtocolError("duplicate key")
            obj[key] = value
        return obj

    def reject_constant(_):
        raise ProtocolError("invalid JSON value")

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                           parse_constant=reject_constant)
    except (ValueError, RecursionError) as error:
        raise ProtocolError("invalid JSON message") from error
    if not isinstance(value, dict):
        raise ProtocolError("expected a JSON object")
    return value


class SSH:
    """Connect to a provisioned, pinned host alias. Never request a PTY or shell."""

    def __init__(self, host_alias: str):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}", host_alias):
            raise ValueError("use a preconfigured SSH host alias")
        self.host_alias = host_alias

    def __call__(self, request: bytes) -> bytes:
        argv = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                "-oClearAllForwardings=yes", "-oForwardAgent=no",
                "-oForwardX11=no", "-oConnectTimeout=5",
                self.host_alias, "kwikmaint-v1"]
        until = time.monotonic() + 10
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as child:
            try:
                # The request is at most 4 KiB, below the Linux empty stdin
                # pipe capacity. Broker must respond once and close stdout.
                child.stdin.write(request)
                child.stdin.close()
                result = bytearray()
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    while True:
                        remaining = until - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise TimeoutError("maintenance SSH deadline exceeded")
                        chunk = child.stdout.read1(MAX_REPLY + 1 - len(result))
                        if not chunk:
                            break
                        result.extend(chunk)
                        if len(result) > MAX_REPLY:
                            raise ProtocolError("maintenance response too large")
                if child.wait(timeout=max(0, until - time.monotonic())) != 0:
                    raise ProtocolError("maintenance SSH failed; verify access and host key")
                return bytes(result)
            finally:
                if child.poll() is None:
                    child.kill()


class Client:
    def __init__(self, transport: Callable[[bytes], bytes]):
        self.transport = transport

    def _request(self, method: str, component: str) -> dict:
        if component not in COMPONENTS:
            raise ValueError("unknown maintenance component")
        correlation = uuid.uuid4().hex
        request = encode({"v": 1, "id": correlation, "method": method,
                          "params": {"component": component}}, MAX_REQUEST)
        reply = decode(self.transport(request), MAX_REPLY)
        if type(reply.get("v")) is not int or reply["v"] != 1 or reply.get("id") != correlation:
            raise ProtocolError("reply does not match request")
        if set(reply) == {"v", "id", "error"}:
            raise ProtocolError("maintenance broker rejected request")
        if set(reply) != {"v", "id", "result"} or not isinstance(reply["result"], dict):
            raise ProtocolError("invalid maintenance response")
        result = reply["result"]
        if result.get("component") != component or not isinstance(result.get("state"), str) or result["state"] not in STATES:
            raise ProtocolError("invalid component observation")
        return result

    def health(self, component: str) -> dict:
        result = self._request("health.get", component)
        if set(result) != {"component", "state"}:
            raise ProtocolError("invalid health response")
        return result

    def plan_recovery(self, component: str) -> dict:
        result = self._request("repair.plan", component)
        if (set(result) != {"component", "state", "action", "requires_operator"}
                or result.get("action") not in ("restart-service", "inspect-further", "none")
                or result.get("requires_operator") is not True):
            raise ProtocolError("invalid repair plan")
        return result
