from asoud_erp.services.secretariat_search import normalise


def test_persian_orthography_and_literal_symbols():
    assert normalise("  دبيرخانه‌ مركزي ") == normalise("دبیرخانه مرکزی")
    assert normalise(" SEC- 001\n") == "sec-001"
    assert normalise("%_") == "%_"
