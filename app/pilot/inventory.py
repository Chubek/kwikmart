"""Replay the SQL-owned inventory journal through the native Ledger bridge."""

from collections.abc import Iterable
from os import PathLike
from pathlib import Path
import re
import subprocess


_IDENTIFIER = re.compile(r"[A-Za-z0-9._-]{1,96}")  # Ledger::valid_identifier
_BALANCE = re.compile(rb"[0-9]{1,19}\n")
_MAX_UNITS = (1 << 63) - 1
_TIMEOUT_SECONDS = 5


def _call(bridge, payload, *args):
    try:
        executable = Path(bridge).resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        raise RuntimeError(f"could not resolve inventory bridge: {error}") from error

    try:
        result = subprocess.run(
            [executable, *args],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("inventory bridge timed out") from error
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"could not run inventory bridge: {error}") from error

    if result.returncode == 2:
        raise ValueError("inventory bridge rejected the stock input")
    if result.returncode != 0:
        raise RuntimeError(f"inventory bridge exited with status {result.returncode}")

    return result.stdout


def backroom(
    bridge: str | PathLike[str],
    kind: str,
    sku: str,
    entries: Iterable[tuple[str, int]],
) -> int:
    """Return the projected balance after replaying every supplied entry."""
    if not isinstance(kind, str) or kind not in ("gfr", "gnfr"):
        raise ValueError("stock kind must be gfr or gnfr")
    if not isinstance(sku, str) or _IDENTIFIER.fullmatch(sku) is None:
        raise ValueError("invalid inventory SKU")
    lines = [" ".join((kind, sku))]
    for operation_id, quantity in entries:
        if not isinstance(operation_id, str) or _IDENTIFIER.fullmatch(operation_id) is None:
            raise ValueError("invalid inventory operation ID")
        if type(quantity) is not int or not 1 <= quantity <= _MAX_UNITS:
            raise ValueError("inventory quantity must be a positive int64")
        lines.append(" ".join((operation_id, str(quantity))))
    output = _call(bridge, ("\n".join(lines) + "\n").encode("ascii"))
    if _BALANCE.fullmatch(output) is None:
        raise RuntimeError("malformed inventory bridge balance")
    balance = int(output)
    if balance > _MAX_UNITS:
        raise RuntimeError("inventory bridge balance exceeds int64")
    return balance


def reorder(bridge, kind, sku, on_hand, demand, lead, review, safety, on_order, pack):
    values = (kind, sku, on_hand, demand, lead, review, safety, on_order, pack)
    output = _call(bridge, (" ".join(map(str, values)) + "\n").encode("ascii"), "reorder")
    if re.fullmatch(rb"[0-9]{1,19}(?: [0-9]{1,19}){3}\n", output) is None:
        raise RuntimeError("malformed reorder proposal")
    names = ("trigger", "order_up_to", "supplier_packs", "supplier_units")
    return dict(zip(names, map(int, output.split())))


def categorize(bridge, kind, description):
    output = _call(bridge, f"{kind}\n{description}\n".encode(), "categorize")
    if re.fullmatch(rb"(bakery|butchery|produce|grocery|operations) [01]\n", output) is None:
        raise RuntimeError("malformed category proposal")
    department, match = output.decode().split()
    return {"department": department, "matched_rule": match == "1"}
