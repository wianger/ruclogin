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


def semester2code(text: str = "2023-2024学年春季学期") -> str:
    """Convert a semester label such as 2023-2024学年春季学期 to 2023-2024-1."""
    year = text[:9]
    semester = "春夏秋冬".index(text[11]) + 1
    return f"{year}-{semester}"


def code2semester(code: str = "2023-2024-1") -> str:
    """Convert a semester code such as 2023-2024-1 to its display label."""
    year = code[:9]
    semester = int(code[10])
    return f"{year}学年{'春夏秋冬'[semester - 1]}季学期"
