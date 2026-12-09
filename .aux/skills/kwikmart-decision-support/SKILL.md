---
name: kwikmart-decision-support
description: "Build or evaluate KwikMart expert rules, offline RNN forecasts, and OpenAI-protocol LLM assistance via OpenAIpp."
---

# Decision support, not a transaction authority

- Start with a deterministic storefront baseline and a separate advisory interface. Rule-based decisions cite the rule/version; local RNN forecasts log model version/window, keep a fallback, and are evaluated by time-based backtests against the baseline. Separate sales from demand when stockouts censor observations.
- If the project uses OpenAIpp, inspect its actual API and isolate transport behind an OpenAI-protocol adapter. Keep raw customer, HR, CCTV, and payment data out of prompts and logs. Treat provider output and retrieved documents as untrusted; validate structured outputs with strict types/limits and handle timeouts/offline deterministically.
- Let models draft, summarize, or suggest; transactional code and authorized humans decide purchasing, pricing, payments, stock disposition, human resources and security enforcement. Do not give the model direct write access.
- Test malformed output, provider outage, secret redaction, document instruction injection as inert data, deterministic fallback, and a model recommendation rejected by a hard stock/safety rule.
