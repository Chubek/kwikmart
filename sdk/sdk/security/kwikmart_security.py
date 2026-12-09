"""KwikMart Security SDK, a separate local-camera and review interface."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
from pathlib import Path
import re
import sqlite3
from typing import Protocol

_MAX_CLIP = 4 * 1024 * 1024


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", value):
        raise ValueError("invalid Security SDK identifier")
    return value


def _clip_digest(payload: bytes) -> str:
    if not isinstance(payload, bytes) or not (1 <= len(payload) <= _MAX_CLIP):
        raise ValueError("clip must be bytes, between 1 byte and 4 MiB")
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class Clip:
    clip_id: str
    camera_id: str
    captured_at: int  # Unix seconds, supplied by a trusted adapter
    payload: bytes


class CameraAdapter(Protocol):
    def next_clip(self) -> Clip | None:
        """Return the next encoded segment from an operator-configured camera."""


class ReviewDetector(Protocol):
    def flag_for_review(self, clip: Clip) -> str | None:
        """Return a known reason code or None; never identify or accuse a person."""


@dataclass(frozen=True)
class Review:
    clip_id: str
    camera_id: str
    reason: str


class TapeSpool:
    """Bounded SQLite spool; unauthenticated clients are not granted access."""

    def __init__(self, db: str | Path, capacity_bytes: int):
        if type(capacity_bytes) is not int or not (1 <= capacity_bytes <= 2**40):
            raise ValueError("invalid spool capacity")
        self.capacity = capacity_bytes
        self.db = sqlite3.connect(db)
        self.db.execute("""CREATE TABLE IF NOT EXISTS clips (
            clip_id TEXT PRIMARY KEY, camera_id TEXT NOT NULL, captured_at INTEGER NOT NULL,
            digest TEXT NOT NULL, payload BLOB NOT NULL)""")

    def __enter__(self) -> TapeSpool:
        return self

    def __exit__(self, *_: object) -> None:
        self.db.close()

    def put(self, clip: Clip) -> bool:
        _identifier(clip.clip_id)
        _identifier(clip.camera_id)
        if type(clip.captured_at) is not int or not (0 <= clip.captured_at < 2**63):
            raise ValueError("invalid capture time")
        digest = _clip_digest(clip.payload)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            prior = self.db.execute(
                "SELECT camera_id,captured_at,digest FROM clips WHERE clip_id=?",
                (clip.clip_id,)).fetchone()
            if prior:
                if prior != (clip.camera_id, clip.captured_at, digest):
                    raise ValueError("clip id reused with different content")
                return False
            used = self.db.execute("SELECT COALESCE(SUM(length(payload)),0) FROM clips").fetchone()[0]
            if used + len(clip.payload) > self.capacity:
                raise BufferError("tape spool full; no clips were evicted")
            self.db.execute("INSERT INTO clips VALUES (?,?,?,?,?)",
                            (clip.clip_id, clip.camera_id, clip.captured_at, digest, clip.payload))
        return True

    def get(self, clip_id: str) -> Clip | None:
        row = self.db.execute(
            "SELECT camera_id,captured_at,digest,payload FROM clips WHERE clip_id=?",
            (_identifier(clip_id),)).fetchone()
        if row is None:
            return None
        camera_id, captured_at, digest, payload = row
        if not hmac.compare_digest(_clip_digest(payload), digest):
            raise ValueError("clip bytes no longer match recorded digest")
        return Clip(clip_id, camera_id, captured_at, payload)


class SecuritySDK:
    """Trusted adapter registry, not a generic plugin loader or credential broker."""

    def __init__(self, spool: TapeSpool, detector: ReviewDetector):
        self.spool = spool
        self._detector = detector
        self._cameras: dict[str, CameraAdapter] = {}

    def enroll_camera(self, camera_id: str, adapter: CameraAdapter) -> None:
        if _identifier(camera_id) in self._cameras:
            raise ValueError("camera id already enrolled")
        self._cameras[camera_id] = adapter

    def capture(self, camera_id: str) -> Review | None:
        adapter = self._cameras[_identifier(camera_id)]
        clip = adapter.next_clip()
        if clip is None:
            return None
        if clip.camera_id != camera_id:
            raise ValueError("camera and segment identity do not match")
        if not self.spool.put(clip):
            return None
        # The stored clip survives an exception from the detector. The host can
        # re-run review_clip by clip ID after it records the error.
        return self.review_clip(clip.clip_id)

    def review_clip(self, clip_id: str) -> Review | None:
        clip = self.spool.get(clip_id)
        if clip is None:
            raise KeyError(clip_id)
        reason = self._detector.flag_for_review(clip)
        if reason is None:
            return None
        if reason not in ("checkout-mismatch", "unmatched-event", "manual-review"):
            raise ValueError("detector returned an unknown reason code")
        return Review(clip_id, clip.camera_id, reason)
