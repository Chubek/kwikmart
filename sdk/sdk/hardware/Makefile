CC ?= cc
CFLAGS ?= -std=c11 -Wall -Wextra -Wpedantic -Werror -O2

.PHONY: check clean
check: test
	./test

test: test.c kwik_hardware.c kwik_hardware.h
	$(CC) $(CFLAGS) test.c kwik_hardware.c -o $@

clean:
	rm -f test
