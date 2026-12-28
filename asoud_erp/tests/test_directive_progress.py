import pytest

from asoud_erp.services.directive_progress import average_progress, progress_for, report_fields


@pytest.mark.parametrize('value', [-1, 101, True, 2.5, '20', {}, []])
def test_percentage_requires_a_bounded_integer(value):
    with pytest.raises(ValueError):
        report_fields({'percentage': value})


def test_optional_fields_and_legacy_unknown_progress():
    assert report_fields({}) == {'percentage': None, 'obstacles': '', 'next_steps': ''}
    assert report_fields({'percentage': 0, 'obstacles': ' delay '})['obstacles'] == 'delay'
    assert progress_for('Pending') == 0
    assert progress_for('In Progress', '{invalid') is None
    assert progress_for('Approved') == 100
    assert progress_for('Awaiting Review', '{"percentage": 100}') == 100
    assert average_progress([20, 100]) == 60
    assert average_progress([20, None]) is None
    assert average_progress([]) is None


@pytest.mark.parametrize('key', ['obstacles', 'next_steps'])
def test_report_text_is_bounded_and_typed(key):
    for value in (None, {}, 'x' * 4001):
        with pytest.raises(ValueError):
            report_fields({key: value})
