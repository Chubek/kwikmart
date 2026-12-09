# KwikMart OpenCode harness skills · 1.0.0

Twenty project-local skills for planning, building and reviewing KwikMart.
These are development playbooks, not an implementation of KwikMart, a plugin
bundle, or a claim that the features already ship. They adopt the checkout's
actual architecture and test commands rather than prescribe a new stack.

## Install into an existing KwikMart checkout

From the checkout root, after downloading the archive (Python 3.8+):

```sh
unzip /path/to/kwikmart-harness-skills.zip -d /tmp/kwikmart-skill-pack
python3 /tmp/kwikmart-skill-pack/install.py --dry-run .
python3 /tmp/kwikmart-skill-pack/install.py .
```

This copies only namespaced skill folders into `.opencode/skills/`. It does
not edit `AGENTS.md`, `opencode.json`, plugins, model/provider settings, or
global skills. Identical folders are skipped. A pre-existing modified skill
with the same ID aborts the preflight without copying any bundled skills.
Inspect and reconcile that conflict manually if you want to adopt the update.
Install into a checkout you control, not a shared directory during other writes.

For a manual install, copy the desired complete folders from
`.opencode/skills/` in this archive, including any references. Copy
`kwikmart-slice` along with `kwikmart-release-evidence` to preserve the latter's
handoff-template link. No dependencies or network access are required by the
installer. Use `python3 install.py --check` to validate the extracted archive.

Open a fresh OpenCode V2 session from the checkout. Mention a skill as
`@kwikmart-receiving-claims`, or let the agent select it. If a skill does
not show up, check the project path, the selected agent's skill permissions,
and whether a later-configured skill source overrides the ID.
See [OpenCode's Skills documentation](https://opencode.ai/docs/skills/).

## Start here

```text
@kwikmart-slice @kwikmart-receiving-claims

Implement a receiving slice for a closed PO line of 12 cases:
accept 10, post the stock once, and draft one claim for the 2 missing.
Use the bundled synthetic receipt scenario. Rerun the same receipt and
demonstrate that stock and claim counts do not change. Do not send the claim.
```

## Skill index

| Area | Skill IDs (prefix each with `kwikmart-`) |
| --- | --- |
| Harness and delivery | `slice`, `release-evidence` |
| Platform boundaries | `sdk-contracts`, `storage-adapters`, `wasm-offline`, `decision-support` |
| Inventory and movement | `inventory-ledger`, `receiving-claims`, `stocking-reorder`, `shrink`, `transfers`, `planogram` |
| Freshness and safety | `lot-recall`, `cold-chain`, `fresh-disposition`, `substitutions` |
| Checkout and operations | `pos-checkout`, `security-sdk`, `workforce`, `social-extensions` |

The slice skill includes an optional ownership/reviewer handoff. The receiving
skill includes synthetic fixture data; it is an example, not a production schema.
The checkout and ledger skills include scenario tables for integration tests.
