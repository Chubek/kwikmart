import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from kwikmaint_sdk import Client, SSH, ProtocolError, MAX_REPLY, decode, encode
from reference_broker import respond

HERE = Path(__file__).resolve().parent


class MaintenanceTest(unittest.TestCase):
    def test_stdio_reference(self):
        def transport(raw):
            return subprocess.check_output([sys.executable, HERE / "reference_broker.py"], input=raw)
        client = Client(transport)
        self.assertEqual(client.health("app")["state"], "stopped")
        self.assertEqual(client.plan_recovery("app")["action"], "restart-service")
        self.assertTrue(client.plan_recovery("app")["requires_operator"])

    def test_disallowed_request(self):
        for method in ["shell.exec", "repair.apply"]:
            request = encode({"v": 1, "id": "a" * 32, "method": method, "params": {}}, 4096)
            reply = decode(respond(request, lambda _: self.fail("observed disallowed call")), MAX_REPLY)
            self.assertEqual(reply["error"], "method-not-allowed")

    def test_reject_duplicate_and_untyped(self):
        with self.assertRaises(ProtocolError):
            decode(b'{"v":1,"v":2}\n', 4096)
        with self.assertRaises(ValueError):
            Client(lambda _: self.fail("sent invalid request")).health("app; restart")
        with self.assertRaises(ValueError):
            SSH("-oProxyCommand=anything")

    def test_ssh_argv_and_reply_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "ssh"
            fake.write_text("#!/bin/sh\n"
                            '[ "$1" = -T ] && [ "$3" = -oStrictHostKeyChecking=yes ] || exit 3\n'
                            'case "$*" in *" register-17 kwikmaint-v1") ;; *) exit 4 ;; esac\n'
                            'exec "$SDK_PY" "$SDK_BROKER"\n')
            fake.chmod(0o700)
            with patch.dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"],
                            SDK_PY=sys.executable, SDK_BROKER=str(HERE / "reference_broker.py")):
                self.assertEqual(Client(SSH("register-17")).health("app")["state"], "stopped")
                fake.write_text("#!/bin/sh\nyes x | head -c 20000\n")
                with self.assertRaisesRegex(ProtocolError, "response too large"):
                    SSH("register-17")(b"{}\n")


if __name__ == "__main__":
    unittest.main()
