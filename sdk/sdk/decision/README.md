# KwikMart Decision SDK

Review-only reorder proposals with interchangeable local expert rules,
a deterministic offline recurrent demo, and an optional OpenAI-compatible
chat-completions provider. No inventory records, orders, or payments are changed.

```sh
make check   # Python 3.10+ and standard library only; no network or API key
make demo
```

```python
from kwikmart_decision import StockSnapshot, expert_rule, rnn_rule

stock = StockSnapshot("coffee-17", 4, (4, 5, 5, 7, 8), lead_days=3)
proposal = expert_rule(stock)
assert proposal.requires_review and proposal.units == 16
offline_experiment = rnn_rule(stock)
```

Use the expert rule as the baseline. Its target is rounded-up mean daily demand
times lead days plus safety units, with the rounding performed after multiplying.
The RNN evolves three hidden units with a fixed tanh recurrent cell, in
oldest-to-newest order; its weights are illustrative, not trained, calibrated,
or asserted to improve stock outcomes. Both paths use validated input, and all
reorder recommendations are capped at 100 units. A proposal is not an approval.

## LLM transport

`llm_rule(snapshot, model, transport)` takes a bytes-in, bytes-out callback.
The default demo passes a deterministic fixture, and tests verify that raw sales
history and the SKU never enter the transport. With a trusted HTTPS provider
and explicit approval:

```python
from os import environ
from kwikmart_decision import https_transport, llm_rule

transport = https_transport(environ["KWIKMART_LLM_BASE_URL"],
                            environ["KWIKMART_LLM_API_KEY"], allow_remote=True)
proposal = llm_rule(stock, "your-provider-model", transport)
```

Use a base URL ending in `/v1`. Only capped numeric inventory bucket indexes
go to the selected provider, and those may still constitute business data.
Do not enable the transport if policy prohibits sharing them. There are no
customer records, addresses, identifiers, payment details, raw sales sequences,
tools, or free-text business inputs in the generated payload. The built-in
transport disables redirects and environment proxies, does not retry, and
bounds copied response bytes. Treat a provider timeout or invalid reply as an
error, show it to a reviewer, and let the caller deliberately choose any fallback.

The model response grammar is exactly an object with `action` and `units`.
The SDK checks action against its allowlist and enforces a consistent integer
quantity. A model cannot provide executable commands, identifiers for other
records, or explanations shown verbatim to staff.

## Optional C++ and Jev integration

- [OpenAIpp](https://github.com/Chubek/OpenAIpp): `examples/openaipp_transport.cpp`
  shows the C++20 method verified against the vendored `<OpenAI.hpp>`:
  `openapipp::high::Client::chat_completions_create_json(...).json`.
  Link the project’s `openaipp::openaipp` target with HTTPS support enabled.
  Feed only the redacted request produced by `llm_request`, and apply the SDK's
  response validation downstream. The example is not enabled by default;
  OpenAIpp materializes the response before the example checks its length, so
  use the Python transport if an in-flight response read cap is required.
- `examples/jev_mock.py` is a read-only route shape for
  `POST /v1/stock/reorder/suggestion`, not a real Jev adapter or server.
  It accepts a stock snapshot and returns a suggestion. Wire it to a verified
  runtime/router with caller authorization and ingress limits before serving it.
