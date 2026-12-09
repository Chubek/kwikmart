from dataclasses import asdict
import json

from kwikmart_decision import StockSnapshot, expert_rule, llm_rule, rnn_rule


def fixture(_request: bytes) -> bytes:
    return b'{"choices":[{"message":{"content":"{\\"action\\":\\"monitor\\",\\"units\\":0}"}}]}'


def main():
    stock = StockSnapshot("demo-17", 4, (4, 5, 5, 7, 8), 3)
    for proposal in (expert_rule(stock), rnn_rule(stock),
                     llm_rule(stock, "fixture-model", fixture)):
        print(json.dumps(asdict(proposal), sort_keys=True))


if __name__ == "__main__":
    main()
