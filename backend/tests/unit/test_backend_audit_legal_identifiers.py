import pytest

from goulash.domain.legal_identifiers import valid_identifier


@pytest.mark.parametrize(("kind", "value"), [
    ("inn", "6671258440"),
    ("inn", "500100732259"),
    ("ogrn", "1086671006619"),
    ("ogrn", "304500116000157"),
])
def test_accepts_each_supported_identifier_with_valid_check_digits(kind, value):
    assert valid_identifier(kind, value)
    wrong_check_digit = (int(value[-1]) + 1) % 10
    assert not valid_identifier(kind, f"{value[:-1]}{wrong_check_digit}")


@pytest.mark.parametrize(("kind", "value"), [
    ("inn", "0000000000"),
    ("inn", "667125844０"),
    ("inn", " 6671258440"),
    ("inn", "50010073259"),
    ("inn", "500100732241"),  # correct final check digit, wrong penultimate check digit
    ("ogrn", "6671258440"),
    ("unknown", "6671258440"),
])
def test_rejects_bad_format_unknown_kind_and_wrong_first_check_digit(kind, value):
    assert not valid_identifier(kind, value)
