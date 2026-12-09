#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -pedantic \
    -I"$here" "$here/tests/check.c" -o "$tmp/check"
"$tmp/check"
case $# in
    0) exit 0 ;;
    2) tilly=$1; cephyr=$2 ;;
    *) echo "usage: $0 [TILLY CEPHYR]" >&2; exit 2 ;;
esac
export TILLY_KERNEL_PATH="$here" TILLY_ALLOW_NATIVE_KERNELS=1
export TILLY_CEPHYR="$cephyr" TILLY_KERNEL_CC="${CC:-cc}"
example="$here/examples/CheckoutAndStock.tly"
"$tilly" check "$example"
"$tilly" run "$example" > "$tmp/actual"
printf '%s\n' 60 1 0 1000 60 5 12 258 3 265 -1 -2 > "$tmp/expected"
diff -u "$tmp/expected" "$tmp/actual"
echo "KwikMart Tilly kernels: OK"
