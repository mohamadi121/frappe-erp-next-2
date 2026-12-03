import pytest

from asoud_erp.services.secretariat_register_codes import canonical, suggest, valid_code, valid_name


@pytest.mark.parametrize(("source", "expected"), [
    (" in-۰١ ", "IN-01"),
    ("كي-۱۲٣", "کی-123"),
    ("out-99", "OUT-99"),
])
def test_register_codes_canonicalise(source, expected):
    assert canonical(source) == expected
    assert valid_code(expected)


@pytest.mark.parametrize("value", ["", "---", "IN 01", "IN\t", "A" * 141, "IN\u200c01", "IN_01", "IN‐01"])
def test_register_codes_reject_invalid_characters(value):
    assert not valid_code(canonical(value))


@pytest.mark.parametrize("value", ["", "   ", "\u200c", "دفتر\u202eخطر", "دفتر\nجدید", "ا" * 141])
def test_register_names_reject_empty_controls_or_excess(value):
    assert not valid_name(value)


def test_first_free_register_code_uses_all_codes_and_can_exceed_two_digits():
    assert valid_name("نامه‌های وارده")
    assert suggest("Incoming", ["in-۰۱", "IN-03", "OUT-02"]) == "IN-02"
    assert suggest("Outgoing", ["OUT-01", "OUT-02"]) == "OUT-03"
    assert suggest("Incoming", [f"IN-{i:02}" for i in range(1, 100)]) == "IN-100"
