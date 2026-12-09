# KwikMart Recovery Console and Maintenance SDK

This is a portable SDK and runnable protocol fixture, not a deployed recovery
server. The fixture returns an example "stopped" state and does not read logs,
authenticate callers, or change the machine. Do not configure production SSH
to run it. A KwikMart server adapter still needs to be wired to the real host
service manager, authorizer, and audit store.

## Placement

Keep this module in the KwikMart repository and version it with releases, but
install the maintenance broker as a separate OS service or SSH forced command.
It must start without the KwikMart process, its database, or its GUI. SSH lives
on the private management network and still depends on the host being up; a
power, OS, or network failure needs out-of-band management or onsite staff.

- **Technician:** an individually authenticated, short-lived, per-store SSH
  terminal session. Start with a recovery menu. A separate break-glass role
  can open an audited terminal. Add desktop view as an explicitly approved,
  short-lived, human-only session on a separate policy; default to view-only
  and never mirror an active checkout or disclose payment information.
- **SDK / AI:** a dedicated noninteractive SSH identity with one authenticated
  request per session. Use OpenSSH's forced command for the production broker,
  no PTY and no forwarding; never interpret SSH_ORIGINAL_COMMAND as a program
  or give the AI free-form shell, desktop input, or access to secrets.
- **Executor:** put privileged actions behind a separate local service. Offer
  registered actions such as restarting one named KwikMart service or restoring
  a signed known-good release. No arbitrary commands, paths, or shell snippets
  in an action request. Require human approval for writes by default. Keep
  inventory, POS transaction history, and payment credentials out of scope.

OpenSSH server reference: https://man.openbsd.org/sshd_config.5
Host identity is pinned via OpenSSH known-hosts or a trusted host CA. Never
auto-enroll an unknown host key during recovery. Use distinct accounts/policies
for people and the SDK, and keep audit records outside the crashed app.

## Protocol and SDK

The host sends or returns one versioned JSON line. Requests have a 4 KiB
limit; responses have a 16 KiB limit. Responses echo the correlation ID.
The transport reserves the remote command name `kwikmaint-v1`; input data is
sent on stdin, not interpolated into SSH command arguments.

```python
from kwikmaint_sdk import Client, SSH

# The alias, account and certificates come from an organization's provisioned
# OpenSSH config. This requires a production broker; do not deploy the fixture.
client = Client(SSH("store17-register4"))
print(client.health("app"))
print(client.plan_recovery("app"))
```

Run the local fixture and tests without an SSH server or real store:

```sh
python3 -m unittest -v
```

`health.get` and `repair.plan` are implemented and covered. `repair.apply` is
intentionally denied. For production, `repair.apply` should accept only a
server-issued action ID and a short-lived, single-use approval tied to the
exact device, observed state, operator and operation. It should recheck the
state before changing anything, use an idempotency key and operation lock,
rate-limit restarts, audit the result, and check readiness before closing the
incident. A restart is not successful merely because the service command
returned zero.

**First integration test:** stop only the KwikMart app, leaving its checkout
ledger and the maintenance entry point untouched. From a management client,
observe `stopped`, propose a restart, require operator approval, then check
readiness and confirm no pending checkout was lost or replayed. Repeat with
an expired approval and assert no action occurred. Add GUI recovery after
this terminal and SDK workflow is proven.
