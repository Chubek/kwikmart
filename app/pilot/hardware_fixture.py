"""Runner for the local native fixture binary; never connects to a device."""

import re
import subprocess
from pathlib import Path

from .hardware_execution import AdapterResult, AdapterStatus


class NativeFixture:
    def __init__(self, bridge, *, modes=None):
        # Executable and fault injection are trusted host setup, never supplied
        # by a device or by a checkout request.
        self._bridge = Path(bridge).resolve(strict=True)
        self._modes = dict(modes or {})

    def __call__(self, intent):
        result = subprocess.run(
            [self._bridge, intent.kind, self._modes.get(intent.job_id, "ok"),
             intent.store_id, intent.lane_id, intent.device_id, intent.job_id],
            input=b"" if intent.kind == "bag-dispense" else intent.payload,
            capture_output=True, timeout=5,
        )
        if result.returncode or not re.fullmatch(rb"[0-5] [01]\r?\n", result.stdout):
            # Subprocess failure does not establish whether the effect happened.
            raise RuntimeError("no trustworthy hardware fixture result")
        status, confirmed = map(int, result.stdout.split())
        return AdapterResult(AdapterStatus(status), confirmed)
