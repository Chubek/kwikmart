"""Turn a synthetic delivery into a typed proposal for the demo ledger."""
from sdk.supply import receive


def main():
    report = receive(12, 10, 6, case_cost_cents=1450)
    if (report.accepted_units, report.short_cases, report.status) != (60, 2, "draft"):
        raise SystemExit("fixture receiving calculation changed")
    print(report.accepted_units)


if __name__ == "__main__":
    main()
