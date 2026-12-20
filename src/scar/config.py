"""`.scars/config.json`: the one reader (#392).

The file is optional. Absent, or present without an `org`, a repository does not
sign promotions. A file that is present but cannot be read, or an `org` that is
present but not a non-empty string, is an error and never "no org": reading a
damaged config as unsigned would let a typo, or a deliberate edit, turn signing
off without anyone deciding to.

`signed_from` is the next free id at the moment signing was turned on. It does
not decide which scars need an act: under an org every judged scar does, unless
it is pinned in `pre_signing`. It bounds the pins (each is below it) and is the
id below which lint offers the pin to add. The config lives in git, so moving
it shows in a pull request.

`pre_signing` pins the scars that were already active when signing was turned
on, as id to record hash (#513). They are the only scars lint lets go without
an act. Which scars predate the org is a fact about history: an id below
`signed_from` cannot prove it, because whoever writes a new file picks its id.
The hash ties each pin to one record, so a pin cannot be reused for a
different scar under the same id, and an edit to a pinned record is seen.
Every pin is below `signed_from`: a scar at or after it was promoted under the
org and must carry an act.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "config.json"
DEFAULT_CANDIDATE_REVIEW_AFTER_MATCHES = 10
# The shape of record.record_hash: "u" and unpadded base64url of a 34-byte
# sha256 multihash. A pin of any other shape could never match a record.
_RECORD_HASH_RE = re.compile(r"u[A-Za-z0-9_-]{46}")
_ID_KEY_RE = re.compile(r"[1-9][0-9]*")


class ConfigError(ValueError):
    """The config exists and says something unusable."""


@dataclass(frozen=True)
class Config:
    org: str | None = None
    signed_from: int | None = None
    # Scar id to the record hash it had when signing was turned on.
    pre_signing: dict[int, str] = field(default_factory=dict)
    # How many shared-matcher matches make a pending candidate worth a review
    # (#536). 0 turns the review-queue row off. Read at report time only, never
    # by a hook. None means the key is present but invalid: a missing key is
    # not a value, so it is NOT the default, and reports show a null threshold.
    candidate_review_after_matches: int | None = DEFAULT_CANDIDATE_REVIEW_AFTER_MATCHES
    # Scars whose near misses are captured (#550): `near_miss.scars`. Opt-in.
    # None means the key is absent or invalid (capture off; an invalid value is
    # also a problem). A missing key is not a value, so None is NOT an empty
    # set. Read it through `observed_scar_ids`, never directly.
    near_miss_scars: frozenset[int] | None = None
    # Problems with preference keys, as data. A preference must never fail
    # `load`: the same load gates signing and `scar promote`, and a typo in a
    # report threshold would stop a repository from promoting. Lint reports
    # each one as an error. Signing keys still raise.
    problems: tuple[str, ...] = ()

    def observed_scar_ids(self) -> frozenset[int]:
        """THE one answer to "which scars are observed" (#550): the scars whose
        near misses are captured. Today only `near_miss.scars`; the holdout
        slice adds every enabled experiment's scars HERE, so no caller ever
        unions two sources. Empty means capture is off."""
        return self.near_miss_scars or frozenset()


def load(scars_dir: Path) -> Config:
    path = Path(scars_dir) / CONFIG_NAME
    if not path.exists():
        return Config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read {CONFIG_NAME}: {exc}") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{CONFIG_NAME} must be a JSON object")
    org = None
    if "org" in raw:
        org = raw["org"]
        if not isinstance(org, str) or not org:
            raise ConfigError(f"{CONFIG_NAME}: org must be a non-empty string")
    signed_from = None
    if "signed_from" in raw:
        signed_from = raw["signed_from"]
        # bool is an int in Python; `true` is not a scar id.
        if type(signed_from) is not int or signed_from < 1:
            raise ConfigError(f"{CONFIG_NAME}: signed_from must be a whole number of 1 or more")
    pre_signing: dict[int, str] = {}
    if "pre_signing" in raw:
        pins = raw["pre_signing"]
        if not isinstance(pins, dict):
            raise ConfigError(f"{CONFIG_NAME}: pre_signing must be an object of scar id "
                              "to record hash")
        for key, value in pins.items():
            if not _ID_KEY_RE.fullmatch(key):
                raise ConfigError(f"{CONFIG_NAME}: pre_signing key {key!r} is not a scar id")
            if not isinstance(value, str) or not _RECORD_HASH_RE.fullmatch(value):
                raise ConfigError(f"{CONFIG_NAME}: pre_signing {key} must be a record hash "
                                  "as `scar lint` prints it")
            pre_signing[int(key)] = value
    candidate_review: int | None = DEFAULT_CANDIDATE_REVIEW_AFTER_MATCHES
    problems: list[str] = []
    if "candidate_review_after_matches" in raw:
        candidate_review = raw["candidate_review_after_matches"]
        # bool is an int in Python; `true` is not a count. 0 is allowed: off.
        if type(candidate_review) is not int or candidate_review < 0:
            candidate_review = None
            problems.append(f"{CONFIG_NAME}: candidate_review_after_matches must be a "
                            "whole number of 0 or more (0 turns it off)")
    near_miss_scars: frozenset[int] | None = None
    if "near_miss" in raw:
        near_miss_scars = _near_miss_scars(raw["near_miss"])
        if near_miss_scars is None:
            problems.append(f"{CONFIG_NAME}: near_miss must be an object with a `scars` "
                            "list of scar ids (whole numbers of 1 or more)")
    return Config(org=org, signed_from=signed_from, pre_signing=pre_signing,
                  candidate_review_after_matches=candidate_review,
                  near_miss_scars=near_miss_scars,
                  problems=tuple(problems))


def _near_miss_scars(value) -> frozenset[int] | None:
    """The ids in `{"scars": [...]}`, or None when the value is unusable. Never
    raises: this is a preference key. `bool` is an int in Python and `true` is
    not a scar id. Duplicates are harmless and collapse into the set."""
    if not isinstance(value, dict) or not isinstance(value.get("scars"), list):
        return None
    ids = value["scars"]
    if any(type(i) is not int or i < 1 for i in ids):
        return None
    return frozenset(ids)


def signing_problem(cfg: Config, next_id: int) -> str | None:
    """Why this config cannot govern a signed repository, or None. One owner of
    the rule for both lint and promote, so promote never creates a state lint
    would refuse. Only meaningful when an org is named."""
    if cfg.org is None:
        return None
    if cfg.signed_from is None:
        return (f"{CONFIG_NAME} names an org but not signed_from; set signed_from to "
                f"the next free id when signing is turned on (next id is {next_id})")
    if cfg.signed_from > next_id:
        return (f"{CONFIG_NAME}: signed_from {cfg.signed_from} is beyond the next id "
                f"{next_id}, so a scar not yet promoted could be pinned in pre_signing")
    late = sorted(i for i in cfg.pre_signing if i >= cfg.signed_from)
    if late:
        return (f"{CONFIG_NAME}: pre_signing pins {', '.join(map(str, late))}, at or "
                f"after signed_from {cfg.signed_from}; a scar promoted under the org "
                "is never pinned, it carries a signed act")
    return None
