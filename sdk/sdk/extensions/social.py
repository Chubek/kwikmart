"""Local social-media drafts, human approval, and a read-only delivery queue."""
from dataclasses import dataclass, field, replace
from datetime import datetime
from html import escape, unescape
import re
from threading import RLock
from uuid import uuid4

if __package__:
    from ._common import clean_text, identifier, instant
else:
    from _common import clean_text, identifier, instant


def sanitize(value):
    """Normalize once, before approval. Content is always plain text."""
    value = clean_text(value, limit=2000)
    # Reject markup rather than silently altering words or intended meaning.
    expanded = unescape(value)
    if re.search(r"[<>]|(?:javascript|vbscript|data)\s*:", expanded, re.I):
        raise ValueError("markup and executable URI schemes are not allowed")
    return value


def display_html(value):
    """Render literal text safely in an HTML text node (not an attribute)."""
    return escape(value, quote=True)


@dataclass(frozen=True)
class Post:
    id: str
    author: str
    channel: str
    content: str = field(repr=False)
    state: str = "draft"
    version: int = 1
    reviewer: str | None = None
    scheduled_at: datetime | None = None


class EditorialQueue:
    def __init__(self, *, channels, editors, reviewers):
        self._channels = frozenset(map(identifier, channels))
        self._editors = frozenset(map(identifier, editors))
        self._reviewers = frozenset(map(identifier, reviewers))
        self._posts = {}
        self._lock = RLock()

    @staticmethod
    def _authorize(actor, allowed):
        if identifier(actor) not in allowed:
            raise PermissionError("actor is not assigned to this workflow")

    def draft(self, actor, channel, content):
        self._authorize(actor, self._editors)
        if identifier(channel) not in self._channels:
            raise ValueError("channel is not configured")
        post = Post(uuid4().hex, actor, channel, sanitize(content))
        with self._lock:
            self._posts[post.id] = post
        return post

    def edit(self, actor, post_id, content):
        self._authorize(actor, self._editors)
        with self._lock:
            post = self._posts[identifier(post_id)]
            if post.author != actor:
                raise PermissionError("only the author can edit")
            if post.state == "queued":
                raise ValueError("cancel the queued post before editing")
            post = replace(post, content=sanitize(content), state="draft",
                           version=post.version+1, reviewer=None, scheduled_at=None)
            self._posts[post.id] = post
            return post

    def drafts(self, actor):
        """Snapshot drafts for review; editors see only their own drafts."""
        self._authorize(actor, self._editors | self._reviewers)
        with self._lock:
            return tuple(post for post in self._posts.values()
                         if post.state == "draft"
                         and (actor in self._reviewers or post.author == actor))

    def review(self, actor, post_id, *, version, approved):
        self._authorize(actor, self._reviewers)
        if type(version) is not int or type(approved) is not bool:
            raise ValueError("review requires a version and explicit decision")
        with self._lock:
            post = self._posts[identifier(post_id)]
            if actor == post.author:
                raise PermissionError("authors cannot review their own posts")
            if post.state != "draft" or post.version != version:
                raise ValueError("only the exact current draft may be reviewed")
            post = replace(post, state="approved" if approved else "rejected", reviewer=actor)
            self._posts[post.id] = post
            return post

    def schedule(self, actor, post_id, when):
        self._authorize(actor, self._editors)
        when = instant(when)
        with self._lock:
            post = self._posts[identifier(post_id)]
            if post.author != actor:
                raise PermissionError("only the author can schedule")
            if post.state != "approved":
                raise ValueError("post has not been approved")
            post = replace(post, state="queued", scheduled_at=when)
            self._posts[post.id] = post
            return post

    def cancel(self, actor, post_id):
        self._authorize(actor, self._editors | self._reviewers)
        with self._lock:
            post = self._posts[identifier(post_id)]
            if post.author != actor and actor != post.reviewer:
                raise PermissionError("only the author or reviewer can cancel")
            if post.state != "queued":
                raise ValueError("only queued posts can be cancelled")
            post = replace(post, state="draft", version=post.version+1,
                           reviewer=None, scheduled_at=None)
            self._posts[post.id] = post
            return post

    def due(self, actor, now):
        """Snapshot of approved posts due for review/export, not publication."""
        self._authorize(actor, self._editors | self._reviewers)
        now = instant(now)
        with self._lock:
            return tuple(sorted((p for p in self._posts.values()
                                 if p.state == "queued" and p.scheduled_at <= now),
                                key=lambda p: (p.scheduled_at, p.id)))
