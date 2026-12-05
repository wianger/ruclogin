from datetime import datetime

from ruclogin.semesters import gen_semester_codes


def test_semester_codes_reach_the_coming_academic_year() -> None:
    """Next year's courses are selected this summer, so its codes must be listed."""
    year = datetime.now().year
    codes = gen_semester_codes().split(",")
    assert f"{year}-{year + 1}-1" in codes
    assert f"{year - 1}-{year}-1" in codes
