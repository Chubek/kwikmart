# Worker handoff / independent review

- Slice and commit/baseline:
- Owned paths and public-interface owner:
- Observable workflow and acceptance properties:
- Contract or schema version and readers/writers:
- Synthetic setup and exact replay/failure command:
- Expected persisted state (entities, counts, status):
- Actual test result, exit status, and skipped boundaries:
- Migration or compatibility risk; rollout stop criterion:
- Reviewer: rerun the real entry point, then check durable state, retry and permission denial where applicable. Record what you independently observed, separate from the implementer report.
