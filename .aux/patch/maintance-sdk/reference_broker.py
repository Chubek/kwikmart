"""Local protocol fixture, deliberately unattached to services and privileges."""
import re
import sys
from kwikmaint_sdk import (
    COMPONENTS, MAX_REQUEST, MAX_REPLY, ProtocolError, STATES, decode, encode,
)


def respond(raw, observe):
    correlation = None
    try:
        request = decode(raw, MAX_REQUEST)
        if set(request) != {"v", "id", "method", "params"}:
            raise ProtocolError("invalid keys")
        candidate = request["id"]
        if not isinstance(candidate, str) or not re.fullmatch(r"[a-f\d]{32}", candidate, re.ASCII):
            raise ProtocolError("invalid id")
        correlation = candidate
        method = request["method"]
        if type(request["v"]) is not int or request["v"] != 1:
            raise ProtocolError("invalid version")
        if method not in ("health.get", "repair.plan"):
            return encode({"v": 1, "id": correlation, "error": "method-not-allowed"}, MAX_REPLY)
        params = request["params"]
        if not isinstance(params, dict) or set(params) != {"component"}:
            raise ProtocolError("only a component identifier is permitted")
        component = params["component"]
        if not isinstance(component, str) or component not in COMPONENTS:
            raise ProtocolError("unknown component")
        state = observe(component)
        if not isinstance(state, str) or state not in STATES:
            state = "unknown"
        result = {"component": component, "state": state}
        if method == "repair.plan":
            action = {"stopped": "restart-service", "running": "none"}.get(state, "inspect-further")
            result.update(action=action, requires_operator=True)
        return encode({"v": 1, "id": correlation, "result": result}, MAX_REPLY)
    except ProtocolError:
        return encode({"v": 1, "id": correlation, "error": "invalid-request"}, MAX_REPLY)


if __name__ == "__main__":
    raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
    sys.stdout.buffer.write(respond(raw, lambda _: "stopped"))
