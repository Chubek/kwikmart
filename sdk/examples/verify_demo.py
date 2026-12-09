"""Run the fixture across the existing Python, C++ and C SDKs."""
import subprocess
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: verify_demo.py NATIVE_DEMO")
    receiver = Path(__file__).with_name("receive.py")
    accepted = subprocess.check_output(
        [sys.executable, "-B", str(receiver)], text=True, timeout=15
    ).strip()
    result = subprocess.check_output([sys.argv[1], accepted], text=True, timeout=15)
    expected = "received=60 sold=2 stock=58 total_cents=258\n"
    if result != expected:
        raise SystemExit(f"unexpected demo output: {result!r}")
    print(result, end="")


if __name__ == "__main__":
    main()
