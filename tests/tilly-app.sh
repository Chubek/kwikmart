#!/bin/sh
set -eu
[ "$#" -eq 3 ] || { echo "usage: $0 TILLY CEPHYR CC" >&2; exit 2; }
# CMake passes absolute paths. Run Marble from the project root.
tilly=$1
export TILLY_CEPHYR="$2" TILLY_KERNEL_CC="$3"
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
export TILLY_KERNEL_PATH="$root/kernels"
export TILLY_ALLOW_NATIVE_KERNELS=1
# Test the committed lock in a fresh directory, without an activated venv.
unset MARBLE_VENV
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
mkdir "$work/app"
cp "$root/Marble.toml" "$root/Marble.lock" "$work/"
cp "$root/app/kwikmart.tly" "$work/app/"
cd "$work"
"$tilly" marble check
"$tilly" marble install --locked
"$tilly" marble run > actual
printf '%s\n' 60 12 258 > expected
diff -u expected actual
