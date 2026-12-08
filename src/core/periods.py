from calendar import monthrange
from datetime import date


def year_period(y):
    return date(y, 1, 1), date(y, 12, 31)


def quarter_period(y, q):
    if q not in (1, 2, 3, 4):
        raise ValueError('quarter must be 1-4')
    m = (q - 1) * 3 + 1
    em = m + 2
    return date(y, m, 1), date(y, em, monthrange(y, em)[1])


def month_period(y, m):
    return date(y, m, 1), date(y, m, monthrange(y, m)[1])


def month_range(sy, sm, ey, em):
    a = date(sy, sm, 1)
    b = date(ey, em, monthrange(ey, em)[1])
    if b < a:
        raise ValueError('end month must not precede start month')
    return a, b
