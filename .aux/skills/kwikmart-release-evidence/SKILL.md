---
name: kwikmart-release-evidence
description: "Review or release a KwikMart change; build a repeatable, evidence-led gate for migrations, compatibility, privacy, and recovery."
---

# Verify a release slice

- Link each acceptance requirement to a reproducible test and realistic seeded state; record actual commands, exit codes, failing assertions or skips. Use the real owning boundary for at least one vertical acceptance test, even when vendor/device endpoints are faked.
- Cover replay and crash-after-side-effect, tenant isolation, negative capability checks, data minimization, deterministic time, fresh install plus upgrade of representative data. Check version compatibility of adapters and event/schema consumers.
- Do not call a migration reversible unless both down/restore path and compatibility were tested. For irreversible changes prefer expand/backfill/validate/contract with a scoped rollout plan, a recovery checkpoint and stop criteria. Do not apply a real production migration with this skill by itself.
- Deliver a short evidence packet: baselines, artifact/version, result path, known limits, rollback/recovery command and owner. See [the handoff template](../kwikmart-slice/references/handoff.md) if the slice has multiple workers.
