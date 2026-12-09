import sqlite3
import tempfile
from pathlib import Path
import unittest

from kwikmart_security import Clip, Review, SecuritySDK, TapeSpool


class Source:
    def __init__(self, clip):
        self.clip = clip

    def next_clip(self):
        return self.clip


class MockDetector:
    def flag_for_review(self, clip):
        return "checkout-mismatch" if clip.payload == b"fixture" else None


class SecurityTests(unittest.TestCase):
    def test_cctv_bridge_to_review_and_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tapes.sqlite"
            clip = Clip("clip-1", "till-1", 1, b"fixture")
            with TapeSpool(db, 100) as spool:
                sdk = SecuritySDK(spool, MockDetector())
                sdk.enroll_camera("till-1", Source(clip))
                self.assertEqual(sdk.capture("till-1"), Review("clip-1", "till-1", "checkout-mismatch"))
                self.assertIsNone(sdk.capture("till-1"))
                sdk.enroll_camera("till-2", Source(clip))
                with self.assertRaisesRegex(ValueError, "identity"):
                    sdk.capture("till-2")
                with self.assertRaises(KeyError):
                    sdk.capture("unenrolled")
            with TapeSpool(db, 100) as reopened:
                self.assertEqual(reopened.get("clip-1"), clip)
                with self.assertRaisesRegex(ValueError, "reused"):
                    reopened.put(Clip("clip-1", "till-1", 2, b"fixture"))
            with sqlite3.connect(db) as external:
                external.execute("UPDATE clips SET payload=?", (b"tamper",))
            with TapeSpool(db, 100) as reopened:
                with self.assertRaisesRegex(ValueError, "digest"):
                    reopened.get("clip-1")

    def test_spool_full_leaves_existing_clip(self):
        with TapeSpool(":memory:", 7) as spool:
            first = Clip("first", "till-1", 1, b"fixture")
            self.assertTrue(spool.put(first))
            with self.assertRaises(BufferError):
                spool.put(Clip("second", "till-1", 2, b"overflow"))
            self.assertEqual(spool.get("first"), first)
            self.assertIsNone(spool.get("second"))


if __name__ == "__main__":
    unittest.main()
