"""Allowed differences between this checkout and the 0.40.0 snapshot (#532).

Each entry is (class_glob, aspect, reason). Rules, enforced by compare.check:
every diff matches an entry, every entry matches at least one diff, and no
entry may match a `preserve:*` class. Empty while the reader is unchanged.
"""

ALLOW: list[tuple[str, str, str]] = []
