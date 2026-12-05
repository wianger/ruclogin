from ruclogin.paths import normalize_domain


def test_normalize_domain() -> None:
    assert normalize_domain("jw.ruc.edu.cn") == "jw"
    assert normalize_domain("v") == "v"
