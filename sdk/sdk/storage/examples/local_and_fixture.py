"""One local SQLite namespace and one simulated hosted namespace."""
from pathlib import Path
import tempfile

from kwikmart_storage import (
    FixtureTransport, MemoryAdapter, Model, Placement, RemoteAdapter, default_registry,
)


def main():
    registry = default_registry()
    with tempfile.TemporaryDirectory() as directory:
        with registry.open("sqlite", Placement.LOCAL, Model.SQL, "inventory",
                           path=Path(directory) / "store.sqlite") as rows:
            first = rows.put("sku-100", {"name": "Tea", "on_hand": 8}, expected=0)
            rows.put(first.key, {"name": "Tea", "on_hand": 7}, expected=first.revision)
            print("Local row:", rows.find_equal(("name",), "Tea")[0].value)

    fixture = FixtureTransport(MemoryAdapter())
    registry.register("fixture", lambda _place, _config: RemoteAdapter(fixture),
                      placements={Placement.LAN, Placement.SAAS})
    with registry.open("fixture", Placement.SAAS, Model.DOCUMENT, "inventory") as docs:
        docs.put("sku-100", {"location": {"warehouse": "north"}}, expected=0)
        print("Simulated SaaS result:", docs.find_equal(("location", "warehouse"), "north")[0].key)


if __name__ == "__main__":
    main()
