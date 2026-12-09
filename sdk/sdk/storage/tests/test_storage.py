import os
import sqlite3
import tempfile
import threading
import unittest

from kwikmart_storage import (
    CapabilityError, Conflict, FixtureTransport, MemoryAdapter, Model,
    Placement, RemoteAdapter, SQLiteAdapter, StorageError, Store, default_registry,
)


class Conformance:
    def test_create_update_delete_and_revision_conflicts(self):
        for model in Model:
            with self.subTest(model=model):
                store = Store(self.adapter, model, "items")
                self.assertIsNone(store.get("sku"))
                a = store.put("sku", {"count": 1}, expected=0)
                self.assertEqual(store.get("sku"), a)
                with self.assertRaises(Conflict) as ctx:
                    store.put("sku", {"count": 2}, expected=0)
                self.assertEqual((ctx.exception.expected, ctx.exception.actual), (0, a.revision))
                b = store.put("sku", {"count": 2}, expected=a.revision)
                self.assertGreater(b.revision, a.revision)
                with self.assertRaises(Conflict):
                    store.delete("sku", expected=a.revision)
                self.assertTrue(store.delete("sku", expected=b.revision))
                self.assertFalse(store.delete("sku", expected=0))
                c = store.put("sku", {"count": 3}, expected=0)
                self.assertGreater(c.revision, b.revision)
                self.assertEqual(store.get("sku"), c)
                self.assertIsNone(Store(self.adapter, model, "other").get("sku"))

    def test_listing_prefix_cursor_and_isolation(self):
        store = Store(self.adapter, Model.KV, "prefix")
        keys = ["b%", "a_0", "a_1", "a_😀", "ai", "Á"]
        for key in reversed(keys):
            store.put(key, None)
        first = store.list(prefix="a_", limit=2)
        second = store.list(prefix="a_", after=first.next_after, limit=2)
        self.assertEqual([x.key for x in first.rows], keys[1:3])
        self.assertEqual(first.next_after, "a_1")
        self.assertEqual([x.key for x in second.rows], keys[3:4])
        self.assertIsNone(second.next_after)
        self.assertEqual(Store(self.adapter, Model.DOCUMENT, "prefix").list().rows, ())
        self.assertIsNone(store.get("absent"))
        self.assertIsNone(store.get("b%").value)

    def test_json_copy_and_validation(self):
        store = Store(self.adapter, Model.DOCUMENT, "json_value")
        doc = {"value": [1]}
        stored = store.put("good", doc)
        doc["value"].append(2)
        stored.value["value"].append(3)
        self.assertEqual(store.get("good").value, {"value": [1]})
        for invalid in (["not an object"], {0: "wrong"}, {"x": float("inf")}, {"x": (1,)}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    store.put("bad", invalid)
        with self.assertRaises(ValueError):
            store.put("none", {"a": "x" * (1024 * 1024)})
        with self.assertRaises(ValueError):
            store.put("bad", {}, expected=True)

    def test_large_json_integers_round_trip(self):
        store = Store(self.adapter, Model.KV, "large_integer")
        value = 10 ** 5000
        saved = store.put("value", value)
        self.assertEqual(saved.value, value)
        self.assertEqual(store.get("value").value, value)

    def test_sql_and_document_queries(self):
        docs = Store(self.adapter, Model.DOCUMENT, "orders")
        sql = Store(self.adapter, Model.SQL, "orders")
        for key, quantity in [("a", False), ("b", 0), ("c", None)]:
            docs.put(key, {"stock": {"quantity": quantity}})
            sql.put(key, {"quantity": quantity})
        docs.put("d", {"stock": {}})
        self.assertEqual([r.key for r in docs.find_equal(("stock", "quantity"), None)], ["c"])
        self.assertEqual([r.key for r in sql.find_equal(("quantity",), 0)], ["b"])
        with self.assertRaises(CapabilityError):
            sql.find_equal(("stock", "quantity"), 0)
        with self.assertRaises(CapabilityError):
            Store(self.adapter, Model.KV, "orders").find_equal(("quantity",), 0)


class MemoryTests(Conformance, unittest.TestCase):
    def setUp(self):
        self.adapter = MemoryAdapter()


class SQLiteTests(Conformance, unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "storage.sqlite")
        self.adapter = SQLiteAdapter(self.path)
        self.addCleanup(self.adapter.close)

    def test_persistence_and_native_sql_durability(self):
        store = Store(self.adapter, Model.SQL, "persistent")
        record = store.put("item-1", {"count": 1})
        store.close()
        with Store(SQLiteAdapter(self.path), Model.SQL, "persistent") as reopened:
            self.assertEqual(reopened.get("item-1"), record)
            next_record = reopened.put("item-1", {"count": 2}, expected=record.revision)
            self.assertGreater(next_record.revision, record.revision)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT payload FROM kwikmart_storage_v1 WHERE key = ?", ("item-1",)
            ).fetchone()[0], '{"count":2}')

    def test_cas_across_concurrent_independent_connections(self):
        store = Store(self.adapter, Model.SQL, "atomic")
        previous = store.put("itm", {"quantity": 0})
        second = Store(SQLiteAdapter(self.path), Model.SQL, "atomic")
        self.addCleanup(second.close)
        gate = threading.Barrier(2)
        results = []
        def write(conn, n):
            try:
                gate.wait(timeout=5)
                results.append(conn.put("itm", {"quantity": n}, expected=previous.revision))
            except Exception as error:
                results.append(error)
        workers = [threading.Thread(target=write, args=(conn, i))
                   for i, conn in enumerate([store, second], start=1)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=10)
        self.assertEqual(len(results), 2)
        failures = [r for r in results if isinstance(r, Exception)]
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(failures[0], Conflict)
        self.assertEqual(store.get("itm").revision, failures[0].actual)


class RemoteTests(Conformance, unittest.TestCase):
    def setUp(self):
        self.transport = FixtureTransport(MemoryAdapter())
        self.adapter = RemoteAdapter(self.transport)

    def test_registry_scoped_adapter_and_no_fallback(self):
        registry = default_registry()
        registry.register("fixture", lambda *_: RemoteAdapter(self.transport, models={Model.KV}),
                          placements={Placement.LAN, Placement.SAAS})
        for place in (Placement.LAN, Placement.SAAS):
            with self.subTest(place=place):
                store = registry.open("fixture", place, Model.KV, "routes")
                store.put("session", place.value)
                self.assertEqual(store.get("session").value, place.value)
        self.assertEqual(self.transport.calls[-1]["operation"], "read")
        with self.assertRaises(CapabilityError):
            registry.open("fixture", Placement.LOCAL, Model.KV, "routes")
        with self.assertRaises(CapabilityError):
            registry.open("fixture", Placement.LAN, Model.SQL, "routes")
        with self.assertRaises(CapabilityError):
            registry.open("sqlite", Placement.SAAS, Model.SQL, "routes")
        with self.assertRaises(CapabilityError):
            registry.open("aws", Placement.SAAS, Model.KV, "routes")

    def test_malformed_wire_version_is_rejected(self):
        store = Store(RemoteAdapter(lambda _: b'{"version":2}'), Model.KV, "version")
        with self.assertRaises(StorageError):
            store.get("record")


if __name__ == "__main__":
    unittest.main()
