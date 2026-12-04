"""Academic-year codes and labels.

Nothing here touches authentication; it lives beside it only because the
academic system speaks in these codes.
"""

from __future__ import annotations

from datetime import date, datetime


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


# The last digit of a code. Autumn was read off a real payload; the rest are
# assumed, 3 and 4 both being the short summer term.
SEASONS = {"1": "秋", "2": "春", "3": "夏", "4": "夏"}


def selectable_codes(today: date | None = None) -> list[str]:
    """The semesters whose courses are being selected at this time of year."""
    today = today or date.today()
    this_year = f"{today.year}-{today.year + 1}"
    last_year = f"{today.year - 1}-{today.year}"
    summer = [f"{last_year}-3", f"{last_year}-4"]
    if today.month >= 11:
        return [f"{this_year}-2"]
    if today.month <= 3:
        return [f"{last_year}-2"]
    if today.month == 4:
        return [f"{last_year}-2", *summer]
    if today.month <= 7:
        return [*summer, f"{this_year}-1"]
    return [f"{this_year}-1"]


def code2semester(code: str) -> str:
    """Convert a semester code such as 2026-2027-1 to its display label."""
    return f"{code[:9]}学年{SEASONS[code[10]]}季学期"
