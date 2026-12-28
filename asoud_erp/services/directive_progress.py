"""Optional structured report values; approval is independent of percentage."""

import json


def report_fields(data):
    value = data.get('percentage')
    if value is not None and (type(value) is not int or not 0 <= value <= 100):
        raise ValueError('درصد پیشرفت باید عدد صحیح بین صفر و صد باشد.')
    result = {'percentage': value}
    for key in ('obstacles', 'next_steps'):
        value = data.get(key, '')
        if not isinstance(value, str) or len(value) > 4000:
            raise ValueError('موانع و اقدامات بعدی باید متن حداکثر چهار هزار نویسه باشند.')
        result[key] = value.strip()
    return result


def progress_for(state, response=None):
    if state == 'Approved':
        return 100
    if response:
        try:
            data = json.loads(response) if isinstance(response, str) else response
            value = data.get('percentage')
            if type(value) is int and 0 <= value <= 100:
                return value
        except (ValueError, TypeError, AttributeError):
            pass
    return 0 if state == 'Pending' else None


def average_progress(values):
    values = list(values)
    if not values or any(value is None for value in values):
        return None
    return round(sum(values) / len(values), 1)
