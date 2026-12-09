"""SQLite transaction boundary for the local receiving pilot."""

import os
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path


_APPLICATION_ID = 0x4B574B4D
_SCHEMA_VERSION = 5
_SCHEMA = (
    """CREATE TABLE items (
        store TEXT NOT NULL, sku TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('gfr', 'gnfr')), uom TEXT NOT NULL,
        PRIMARY KEY (store, sku)
    )""",
    """CREATE TABLE orders (
        store TEXT NOT NULL, po TEXT NOT NULL, sku TEXT NOT NULL,
        expected_cases INTEGER NOT NULL CHECK (expected_cases >= 0),
        units_per_case INTEGER NOT NULL CHECK (units_per_case > 0),
        case_cost_cents INTEGER NOT NULL CHECK (case_cost_cents >= 0),
        accepted_cases INTEGER NOT NULL DEFAULT 0 CHECK (accepted_cases >= 0),
        rejected_cases INTEGER NOT NULL DEFAULT 0 CHECK (rejected_cases >= 0),
        closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0, 1)),
        revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
        PRIMARY KEY (store, po, sku),
        FOREIGN KEY (store, sku) REFERENCES items(store, sku)
    )""",
    """CREATE TABLE receipts (
        store TEXT NOT NULL, operation_id TEXT NOT NULL, po TEXT NOT NULL,
        sku TEXT NOT NULL, lot TEXT NOT NULL, location TEXT NOT NULL,
        accepted_cases INTEGER NOT NULL CHECK (accepted_cases >= 0),
        rejected_cases INTEGER NOT NULL CHECK (rejected_cases >= 0),
        accepted_units INTEGER NOT NULL CHECK (accepted_units >= 0),
        actor TEXT NOT NULL, reviewer TEXT, recorded_at TEXT NOT NULL,
        PRIMARY KEY (store, operation_id),
        FOREIGN KEY (store, po, sku) REFERENCES orders(store, po, sku)
    )""",
    """CREATE TABLE movements (
        seq INTEGER PRIMARY KEY, store TEXT NOT NULL, operation_id TEXT NOT NULL,
        sku TEXT NOT NULL, lot TEXT NOT NULL, location TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        UNIQUE (store, operation_id),
        FOREIGN KEY (store, operation_id) REFERENCES receipts(store, operation_id),
        FOREIGN KEY (store, sku) REFERENCES items(store, sku)
    )""",
    "CREATE INDEX movement_stock_history ON movements(store, sku, seq)",
    """CREATE TABLE discrepancies (
        store TEXT NOT NULL, operation_id TEXT NOT NULL,
        short_cases INTEGER NOT NULL CHECK (short_cases >= 0),
        rejected_cases INTEGER NOT NULL CHECK (rejected_cases >= 0),
        overage_cases INTEGER NOT NULL CHECK (overage_cases >= 0),
        PRIMARY KEY (store, operation_id),
        FOREIGN KEY (store, operation_id) REFERENCES receipts(store, operation_id)
    )""",
    """CREATE TABLE claims (
        store TEXT NOT NULL, operation_id TEXT NOT NULL,
        claim_cents INTEGER NOT NULL CHECK (claim_cents > 0),
        status TEXT NOT NULL CHECK (status = 'draft'),
        PRIMARY KEY (store, operation_id),
        FOREIGN KEY (store, operation_id) REFERENCES discrepancies(store, operation_id)
    )""",
    """CREATE TABLE operations (
        store TEXT NOT NULL, operation_id TEXT NOT NULL,
        payload TEXT NOT NULL, result TEXT NOT NULL,
        PRIMARY KEY (store, operation_id),
        FOREIGN KEY (store, operation_id) REFERENCES receipts(store, operation_id)
    )""",
)

_INVENTORY_SCHEMA = (
    """CREATE TABLE inventory_actions (
        store TEXT NOT NULL, operation_id TEXT NOT NULL, sku TEXT NOT NULL,
        payload TEXT NOT NULL, result TEXT NOT NULL, recorded_at TEXT NOT NULL,
        PRIMARY KEY (store, operation_id),
        FOREIGN KEY (store, sku) REFERENCES items(store, sku)
    )""",
    "CREATE INDEX inventory_actions_by_sku ON inventory_actions(store, sku)",
    """CREATE TABLE refills (
        store TEXT NOT NULL, operation_id TEXT NOT NULL, sku TEXT NOT NULL,
        lot TEXT NOT NULL, source TEXT NOT NULL, destination TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        PRIMARY KEY (store, operation_id),
        FOREIGN KEY (store, operation_id) REFERENCES inventory_actions(store, operation_id)
            DEFERRABLE INITIALLY DEFERRED
    )""",
    "CREATE INDEX refills_by_sku ON refills(store, sku)",
    """CREATE TABLE lot_holds (
        store TEXT NOT NULL, sku TEXT NOT NULL, lot TEXT NOT NULL, reason TEXT NOT NULL,
        PRIMARY KEY (store, sku, lot, reason),
        FOREIGN KEY (store, sku) REFERENCES items(store, sku)
    )""",
    """CREATE TABLE reservations (
        store TEXT NOT NULL, reservation_id TEXT NOT NULL, sku TEXT NOT NULL,
        lot TEXT NOT NULL, area TEXT NOT NULL CHECK (area IN ('shelf', 'backroom')),
        location TEXT NOT NULL, quantity INTEGER NOT NULL CHECK (quantity > 0),
        status TEXT NOT NULL CHECK (status IN ('active', 'review', 'released')),
        PRIMARY KEY (store, reservation_id),
        FOREIGN KEY (store, reservation_id) REFERENCES inventory_actions(store, operation_id)
            DEFERRABLE INITIALLY DEFERRED
    )""",
    "CREATE INDEX reservations_by_sku ON reservations(store, sku, status)",
)

_CHECKOUT_SCHEMA = (
    """CREATE TABLE sales (
        store TEXT NOT NULL, sale_id TEXT NOT NULL, payload TEXT NOT NULL,
        quote TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN
            ('prepared', 'awaiting', 'declined', 'committed', 'reconcile', 'cancelled', 'refunded')),
        created_at TEXT NOT NULL,
        PRIMARY KEY (store, sale_id)
    )""",
    """CREATE TABLE checkout_events (
        seq INTEGER PRIMARY KEY, store TEXT NOT NULL, sale_id TEXT NOT NULL,
        action TEXT NOT NULL, actor TEXT NOT NULL, detail TEXT NOT NULL, recorded_at TEXT NOT NULL,
        FOREIGN KEY (store, sale_id) REFERENCES sales(store, sale_id)
    )""",
    "CREATE INDEX checkout_events_by_sale ON checkout_events(store, sale_id, seq)",
    """CREATE TABLE checkout_allocations (
        store TEXT NOT NULL, sale_id TEXT NOT NULL, sku TEXT NOT NULL,
        lot TEXT NOT NULL, location TEXT NOT NULL, quantity INTEGER NOT NULL CHECK (quantity > 0),
        status TEXT NOT NULL CHECK (status IN ('active', 'review', 'released', 'sold')),
        PRIMARY KEY (store, sale_id, sku, lot, location),
        FOREIGN KEY (store, sale_id) REFERENCES sales(store, sale_id),
        FOREIGN KEY (store, sku) REFERENCES items(store, sku)
    )""",
    "CREATE INDEX checkout_stock_by_sku ON checkout_allocations(store, sku, status)",
    """CREATE TABLE tenders (
        store TEXT NOT NULL, sale_id TEXT NOT NULL, cents INTEGER NOT NULL CHECK (cents >= 0),
        status TEXT NOT NULL CHECK (status IN ('pending', 'unknown', 'declined', 'confirmed', 'cancelled')),
        updated_at TEXT NOT NULL, PRIMARY KEY (store, sale_id),
        FOREIGN KEY (store, sale_id) REFERENCES sales(store, sale_id)
    )""",
    """CREATE TABLE simulated_tenders (
        store TEXT NOT NULL, sale_id TEXT NOT NULL, cents INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('confirmed', 'declined')),
        PRIMARY KEY (store, sale_id),
        FOREIGN KEY (store, sale_id) REFERENCES tenders(store, sale_id)
    )""",
    """CREATE TABLE simulated_refunds (
        store TEXT NOT NULL, sale_id TEXT NOT NULL, cents INTEGER NOT NULL,
        reviewer TEXT NOT NULL, reason TEXT NOT NULL, recorded_at TEXT NOT NULL,
        PRIMARY KEY (store, sale_id),
        FOREIGN KEY (store, sale_id) REFERENCES simulated_tenders(store, sale_id)
    )""",
    """CREATE TABLE fulfillment_jobs (
        store TEXT NOT NULL, sale_id TEXT NOT NULL, kind TEXT NOT NULL, unit INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'unknown', 'done')),
        PRIMARY KEY (store, sale_id, kind, unit),
        FOREIGN KEY (store, sale_id) REFERENCES sales(store, sale_id)
    )""",
    """CREATE TABLE simulated_device_effects (
        store TEXT NOT NULL, sale_id TEXT NOT NULL, kind TEXT NOT NULL, unit INTEGER NOT NULL,
        PRIMARY KEY (store, sale_id, kind, unit),
        FOREIGN KEY (store, sale_id, kind, unit) REFERENCES fulfillment_jobs(store, sale_id, kind, unit)
    )""",
)


_HARDWARE_SPOOL_SCHEMA = (
    "ALTER TABLE fulfillment_jobs ADD COLUMN job_id TEXT",
    "UPDATE fulfillment_jobs SET job_id = 'job-' || lower(hex(randomblob(16)))",
    "CREATE UNIQUE INDEX fulfillment_job_id ON fulfillment_jobs(job_id)",
    "ALTER TABLE fulfillment_jobs ADD COLUMN lane_id TEXT",
    "ALTER TABLE fulfillment_jobs ADD COLUMN device_id TEXT",
    """ALTER TABLE fulfillment_jobs ADD COLUMN device_payload BLOB CHECK (
        (lane_id IS NULL AND device_id IS NULL AND device_payload IS NULL) OR
        (lane_id IS NOT NULL AND device_id IS NOT NULL AND (
            (kind IN ('receipt', 'bag-print') AND typeof(device_payload) = 'blob'
             AND length(device_payload) BETWEEN 1 AND 4096) OR
            (kind = 'bag-dispense' AND typeof(device_payload) = 'integer' AND device_payload = 1)
        )))""",
    """CREATE TRIGGER require_fulfillment_id BEFORE INSERT ON fulfillment_jobs
       WHEN NEW.job_id IS NULL
       BEGIN SELECT RAISE(ABORT, 'fulfillment job ID required'); END""",
    """CREATE TRIGGER immutable_fulfillment_intent BEFORE UPDATE ON fulfillment_jobs
       WHEN NEW.job_id IS NOT OLD.job_id OR NEW.store IS NOT OLD.store
         OR NEW.sale_id IS NOT OLD.sale_id OR NEW.kind IS NOT OLD.kind OR NEW.unit IS NOT OLD.unit
         OR (OLD.lane_id IS NOT NULL AND (NEW.lane_id IS NOT OLD.lane_id
           OR NEW.device_id IS NOT OLD.device_id OR NEW.device_payload IS NOT OLD.device_payload))
       BEGIN SELECT RAISE(ABORT, 'fulfillment intent is immutable'); END""",
    """CREATE TABLE hardware_attempts (
        job_id TEXT PRIMARY KEY NOT NULL REFERENCES fulfillment_jobs(job_id),
        attempt_id TEXT NOT NULL UNIQUE, actor TEXT NOT NULL, claimed_at TEXT NOT NULL,
        state TEXT CHECK (state IN ('not-dispatched', 'uncertain', 'returned')),
        reason TEXT, final INTEGER CHECK (final IN (0, 1)),
        adapter_status INTEGER CHECK (adapter_status BETWEEN 0 AND 5),
        confirmed INTEGER CHECK (confirmed BETWEEN 0 AND 1),
        evidence_source TEXT, recorded_at TEXT
    )""",
)


_HARDWARE_RECONCILIATION_SCHEMA = (
    """CREATE TABLE hardware_reviews (
        seq INTEGER PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES hardware_attempts(attempt_id),
        review_id TEXT NOT NULL, reviewer TEXT NOT NULL, source TEXT NOT NULL,
        evidence_ref TEXT NOT NULL,
        finding TEXT NOT NULL CHECK (finding IN ('uncertain', 'confirmed', 'not-delivered')),
        recorded_at TEXT NOT NULL, UNIQUE (attempt_id, review_id)
    )""",
    """CREATE TABLE hardware_training_followups (
        attempt_id TEXT PRIMARY KEY NOT NULL, review_id TEXT NOT NULL,
        authorization_id TEXT NOT NULL, approver TEXT NOT NULL,
        followup_id TEXT NOT NULL UNIQUE,
        action TEXT NOT NULL CHECK (action IN ('reprint', 'bag-remainder')),
        recorded_at TEXT NOT NULL,
        FOREIGN KEY (attempt_id, review_id) REFERENCES hardware_reviews(attempt_id, review_id)
    )""",
)


@contextmanager
def write(connection):
    """Reserve the write lock before reading any state used for a mutation."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise


def _identity(connection):
    row = connection.execute(
        "SELECT application_id, user_version FROM pragma_application_id(), pragma_user_version()"
    ).fetchone()
    return tuple(row)


def _initialize(connection):
    current = (_APPLICATION_ID, _SCHEMA_VERSION)
    if _identity(connection) == current:
        return
    # Concurrent first use may commit the schema before we acquire the lock.
    with write(connection):
        identity = _identity(connection)
        if identity == current:
            return
        if identity == (0, 0) and not connection.execute(
            "SELECT 1 FROM sqlite_schema LIMIT 1"
        ).fetchone():
            for statement in _SCHEMA:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
            old_version = 1
        elif identity[0] == _APPLICATION_ID and identity[1] in (1, 2, 3, 4):
            old_version = identity[1]
        else:
            raise ValueError("unsupported receiving pilot database or schema version")
        if old_version == 1:
            for statement in _INVENTORY_SCHEMA:
                connection.execute(statement)
        if old_version <= 2:
            for statement in _CHECKOUT_SCHEMA:
                connection.execute(statement)
        if old_version <= 3:
            for statement in _HARDWARE_SPOOL_SCHEMA:
                connection.execute(statement)
        for statement in _HARDWARE_RECONCILIATION_SCHEMA:
            connection.execute(statement)
        connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")


def connect(path):
    connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        _initialize(connection)
    except BaseException:
        connection.close()
        raise
    return connection


def backup(connection, destination):
    """Create a checked SQLite snapshot without replacing an existing file."""
    destination = Path(destination).absolute()
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        snapshot = Path(directory) / "snapshot.sqlite"
        target = sqlite3.connect(snapshot)
        try:
            connection.backup(target)
            if target.execute("PRAGMA quick_check").fetchall() != [("ok",)] or target.execute(
                "PRAGMA foreign_key_check"
            ).fetchone():
                raise RuntimeError("backup failed SQLite integrity checks")
        finally:
            target.close()
        snapshot.chmod(0o600)
        os.link(snapshot, destination)
    return {"backup": str(destination), "schema_version": _SCHEMA_VERSION}
