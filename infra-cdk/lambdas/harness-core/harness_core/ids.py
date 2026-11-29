# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""ID and timestamp helpers.

IDs are ULIDs (https://github.com/ulid/spec): 26 Crockford base32 characters,
a 48-bit millisecond timestamp followed by 80 random bits. They sort
lexicographically by creation time, which is what the single-table keys rely
on. Implemented here to avoid a dependency for ~20 lines of code.
"""

import os
import time
from datetime import datetime, timezone

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_ulid(timestamp_ms: int | None = None) -> str:
    """Return a new ULID string.

    Args:
        timestamp_ms: Milliseconds since the epoch; defaults to now.
    """
    ts = int(time.time() * 1000) if timestamp_ms is None else timestamp_ms
    if not 0 <= ts < 2**48:
        raise ValueError("timestamp_ms out of range for a ULID")
    value = (ts << 80) | int.from_bytes(os.urandom(10), "big")
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def utc_now() -> datetime:
    """Current UTC time, truncated to milliseconds (the precision we store)."""
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


def to_iso(value: datetime) -> str:
    """Format a datetime as ISO 8601 UTC with millisecond precision and a Z.

    Fixed width, so the strings sort in time order (stage event sort keys
    depend on this).
    """
    value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"
