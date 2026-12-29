"""
Spool layer — decouples providers from the HTTP/UI layer.

Providers write their output to per-feed spool files ("feeds") on their own
triggers (motion events, intervals, manual refresh). The HTTP layer serves
only what's in the spool; all fetch/refresh smarts live behind it.

    SpoolStore      — atomic per-feed JSON envelopes + in-memory manifest index
    RefreshPolicy   — when a feed's envelope is stale (reuses cache predicates)
    FeedSpec        — one feed: name, fetch function, policy, flags
    SpoolScheduler  — background loop that keeps feeds fresh per policy
"""

from .store import SpoolStore
from .policy import RefreshPolicy
from .feeds import FeedSpec, FeedContext, build_feeds
from .scheduler import SpoolScheduler

__all__ = [
    "SpoolStore",
    "RefreshPolicy",
    "FeedSpec",
    "FeedContext",
    "build_feeds",
    "SpoolScheduler",
]
