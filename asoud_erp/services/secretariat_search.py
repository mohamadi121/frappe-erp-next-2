"""Normalise the user query and its SQL expression identically."""

REPLACEMENTS = (("ي", "ی"), ("ى", "ی"), ("ك", "ک"), (" ", ""), ("\u200c", ""), ("\u200d", ""),
                ("\u00a0", ""), ("\t", ""), ("\r", ""), ("\n", "")) + tuple(
                    zip("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789", strict=True))


def normalise(value):
    for old, new in REPLACEMENTS:
        value = value.replace(old, new)
    return value.lower()


def sql_normalise(column):
    # Only accepts fixed, internal SQL expressions. All user input is parameterised.
    for old, new in REPLACEMENTS:
        column = f"replace({column}, '{old}', '{new}')"
    return f"lower({column})"
