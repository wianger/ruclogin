"""Academic-year codes and labels.

Nothing here touches authentication; it lives beside it only because the
academic system speaks in these codes.
"""

from __future__ import annotations

from datetime import datetime


def gen_semester_codes() -> str:
    """Semester codes worth asking about, oldest first.

    Reaches one academic year past the current one: courses for the coming year
    are selected in the summer before it, which is exactly when this runs.
    """
    now_year = datetime.now().year
    codes = [
        f"{year - 1}-{year}-{semester}"
        for year in range(now_year - 3, now_year + 2)
        for semester in [1, 2, 4]
    ]
    return ",".join(codes)
