from datetime import date

MONTHLY_REPORT_MONTHS = 12


def last_month_starts(today, count=MONTHLY_REPORT_MONTHS):
    """First day of each of the last ``count`` months, oldest first.

    The window ends with the month containing ``today``, so the newest
    month is the current, unfinished one.
    """
    index = today.year * 12 + (today.month - 1)
    return [
        date((i // 12), (i % 12) + 1, 1)
        for i in range(index - count + 1, index + 1)
    ]


def monthly_trend(month_starts, counts):
    """Zero-filled ``[{"month": "YYYY-MM", "count": n}]`` for the months.

    ``counts`` maps ``(year, month)`` to a count.
    """
    return [
        {
            "month": f"{start.year}-{start.month:02d}",
            "count": counts.get((start.year, start.month), 0),
        }
        for start in month_starts
    ]
