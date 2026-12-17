"""The longest span of the recorder that a tool reads in one call, and the option that lifts it.

A read of the recorder in a span runs in the recorder's executor and takes each row of
the span before a tool's limit on rows cuts them, so its work grows with the span. A
call that ends early does not stop that read. So a tool refuses a span longer than its
limit before any read, and the option allow_long_span lifts the limit for one call.
"""

from __future__ import annotations

import datetime
from typing import Any

ALLOW_KEY = "allow_long_span"
ALLOW_TEXT = (
    "True to read a span longer than this tool's limit. Set it only when the user "
    "explicitly allowed this call's long span: the read takes each recorder row of "
    "the span, and Home Assistant can lag while it runs."
)
UNITS = ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second"))


def span_text(span: datetime.timedelta) -> str:
    """Return a span as a count of its largest whole unit, such as `7 days`."""
    seconds = int(span.total_seconds())
    for size, unit in UNITS:
        if seconds >= size and seconds % size == 0:
            count = seconds // size
            return f"{count} {unit}" + ("" if count == 1 else "s")
    return f"{seconds} seconds"


def span_refusal(
    start: datetime.datetime,
    end: datetime.datetime,
    limit: datetime.timedelta,
    arguments: dict[str, Any],
) -> str | None:
    """Return the refusal of a span longer than `limit`, or None when the call may read it."""
    if end - start <= limit or arguments.get(ALLOW_KEY) is True:
        return None
    return (
        f"The span from {start.isoformat()} to {end.isoformat()} is longer than this "
        f"call's limit of {span_text(limit)}. Split it into calls of at most "
        f"{span_text(limit)}, or give {ALLOW_KEY} true when the user explicitly "
        "allowed this long span."
    )
