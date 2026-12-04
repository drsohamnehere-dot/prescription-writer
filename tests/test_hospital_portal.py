import pytest

from hospital_portal import _age_band, _normal_phone, _normal_registration


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("9876543210", "+919876543210"),
        ("+91 98765 43210", "+919876543210"),
        ("919876543210", "+919876543210"),
        ("+447700900123", "+447700900123"),
    ],
)
def test_normal_phone(value, expected):
    assert _normal_phone(value) == expected


@pytest.mark.parametrize("value", ["", "123", "abc", "123456789012345678901"])
def test_reject_invalid_phone(value):
    with pytest.raises(ValueError):
        _normal_phone(value)


def test_normal_registration():
    assert _normal_registration(" opd/2026-001 ") == "OPD/2026-001"


@pytest.mark.parametrize("value", ["", "ab", "  ", "??"])
def test_reject_invalid_registration(value):
    with pytest.raises(ValueError):
        _normal_registration(value)


@pytest.mark.parametrize(
    ("age", "expected"),
    [(0, "0-17"), (17, "0-17"), (18, "18-44"), (44, "18-44"),
     (45, "45-64"), (64, "45-64"), (65, "65+"), (120, "65+")],
)
def test_age_band(age, expected):
    assert _age_band(age) == expected


def test_invalid_age_band():
    assert _age_band("unknown") is None
    assert _age_band(-1) is None
    assert _age_band(121) is None
