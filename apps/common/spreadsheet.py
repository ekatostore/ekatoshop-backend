"""
Spreadsheet (CSV / Excel) formula injection guard. A cell that starts with = + - @ (or a
tab / carriage return) is run as a FORMULA when opened in Excel or Sheets - e.g. a customer
named =HYPERLINK("https://evil...","Click"). Prefix such text with an apostrophe so it's shown
as text. Numbers, dates and None pass through untouched.
"""
_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    if isinstance(value, str) and value.startswith(_TRIGGERS):
        return "'" + value
    return value


def safe_row(row):
    return [safe_cell(v) for v in row]
