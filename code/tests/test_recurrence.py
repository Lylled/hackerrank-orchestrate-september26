from datetime import date, timedelta
from decimal import Decimal

from buyorwait.cash_state import CashItem, build_cash_items
from buyorwait.recurrence import detect_series, project_all
from factories import b0_events, event, monthly

RD = date(2026, 3, 10)
HORIZON = 90


def _proj(events, existing=()):
    return [(i.on, i.amount) for i in project_all(detect_series(events, RD), RD, HORIZON, list(existing))]


def test_b0_projects_rent_and_salary():
    got = _proj(b0_events())
    assert got == [
        (date(2026, 3, 25), Decimal("12000")),
        (date(2026, 4, 1), Decimal("-5000")),
        (date(2026, 4, 25), Decimal("12000")),
        (date(2026, 5, 1), Decimal("-5000")),
        (date(2026, 5, 25), Decimal("12000")),
        (date(2026, 6, 1), Decimal("-5000")),
    ]


def test_ec10_single_salary_not_projected():
    evs = [e for e in b0_events() if e.category == "rent"]
    evs += [event(date(2026, 2, 25), "12000", direction="credit", category="salary")]
    assert all(a < 0 for _, a in _proj(evs))


def test_two_salaries_are_enough():
    evs = monthly(25, [(2026, 1), (2026, 2)], "12000", direction="credit", category="salary")
    assert _proj(evs)[0] == (date(2026, 3, 25), Decimal("12000"))


def test_ec11_lowest_recent_salary():
    evs = [event(date(2025, 12, 25), "12000", direction="credit", category="salary"),
           event(date(2026, 1, 25), "11400", direction="credit", category="salary"),
           event(date(2026, 2, 25), "12600", direction="credit", category="salary")]
    assert _proj(evs)[0] == (date(2026, 3, 25), Decimal("11400"))


def test_variable_income_is_not_projected():
    """Pay that swings by more than a quarter between payments (gig payouts, commission) is not
    dependable income, even when it is categorised as salary."""
    amounts = ["74000", "41000", "62000", "83000"]
    evs = [event(date(2026, 2, 16) + timedelta(days=7 * k), a, direction="credit", category="salary",
                 description=f"Platform payout {k}") for k, a in enumerate(amounts)]
    assert _proj(evs) == []


def test_two_differing_salaries_are_still_projected():
    """A prorated first salary next to a full one is too little history to call the pay variable."""
    evs = [event(date(2026, 1, 25), "6000", direction="credit", category="salary"),
           event(date(2026, 2, 25), "12000", direction="credit", category="salary")]
    assert _proj(evs)[0] == (date(2026, 3, 25), Decimal("6000"))


def test_ten_day_cadence_is_projected():
    """Any steady gap between weekly and monthly is a cadence (e.g. groceries every 10 days)."""
    evs = [event(date(2026, 1, 9) + timedelta(days=10 * k), "300", category="groceries",
                 description=f"Shop {k}") for k in range(6)]
    got = _proj(evs)
    assert [d for d, _ in got[:3]] == [date(2026, 3, 10), date(2026, 3, 20), date(2026, 3, 30)]
    assert all(a == Decimal("-300") for _, a in got)


def test_uneven_gaps_are_not_a_cadence():
    evs = [event(date(2026, 1, 9) + timedelta(days=d), "300", category="groceries", description=f"Shop {d}")
           for d in (0, 10, 16, 30, 35, 50)]
    assert _proj(evs) == []


def test_c1_variable_debit_uses_recent_upper_median():
    """Upper median: the higher middle value of the recent amounts (610, 700, 820, 950 -> 820)."""
    amounts = ["700", "950", "820", "610"]
    evs = [event(date(2026, 2, 9) + timedelta(days=7 * k), a, category="groceries",
                 description=f"Shop {k}") for k, a in enumerate(amounts)]
    got = _proj(evs)
    assert got[0] == (date(2026, 3, 16), Decimal("-820"))
    assert {a for _, a in got} == {Decimal("-820")}
    assert len(got) == 12  # weekly 03-16..06-01 inside the window ending 06-07


def test_irregular_series_not_projected():
    evs = [event(date(2026, 1, 3), "100", category="shopping"),
           event(date(2026, 1, 19), "100", category="shopping"),
           event(date(2026, 2, 27), "100", category="shopping")]
    assert _proj(evs) == []


def test_ended_series_not_projected():
    evs = monthly(5, [(2025, 9), (2025, 10), (2025, 11), (2025, 12)], "300", category="gym")
    assert _proj(evs) == []


def test_several_days_per_month_detected():
    evs = []
    for y, m in [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]:
        evs += [event(date(y, m, d), "500", direction="credit", category="salary") for d in (4, 11, 18, 25)]
    evs += [event(date(2026, 3, 4), "500", direction="credit", category="salary")]
    got = _proj(evs)
    assert got[:3] == [(date(2026, 3, 11), Decimal("500")), (date(2026, 3, 18), Decimal("500")),
                       (date(2026, 3, 25), Decimal("500"))]


def test_one_off_row_falls_back_to_description_series():
    evs = monthly(15, [(2025, 12), (2026, 1), (2026, 2)], "9000", direction="credit", category="salary",
                  description="Payroll credit")
    evs += [event(date(2026, 2, 20), "3000", direction="credit", category="salary", description="Arrears")]
    assert _proj(evs)[0] == (date(2026, 3, 15), Decimal("9000"))


def test_refunds_never_projected():
    evs = monthly(5, [(2025, 12), (2026, 1), (2026, 2), (2026, 3)], "50", direction="credit",
                  category="shopping", event_type="refund")
    assert _proj(evs) == []


def test_scheduled_row_replaces_projection():
    scheduled = CashItem(date(2026, 3, 26), Decimal("12500"), "ev_s", "scheduled", "salary")
    got = _proj(b0_events(), [scheduled])
    assert (date(2026, 3, 25), Decimal("12000")) not in got
    assert (date(2026, 4, 25), Decimal("12000")) in got


def test_no_recent_history_projects_nothing():
    old = monthly(1, [(2025, 1), (2025, 2), (2025, 3), (2025, 4)], "5000", category="rent")
    assert _proj(old) == []
    assert _proj([]) == []


def test_series_metadata_for_spending_changes():
    evs = monthly(13, [(2025, 12), (2026, 1), (2026, 2)], "306.9", category="delivery_membership",
                  flexibility="stoppable")
    series = detect_series(evs, RD)
    assert len(series) == 1
    assert series[0].latest_event_id == evs[-1].event_id and series[0].flexibility == "stoppable"


def test_ended_cluster_dropped_from_multi_day_series():
    evs = []
    for y, m in [(2025, 10), (2025, 11), (2025, 12), (2026, 1), (2026, 2)]:
        evs.append(event(date(y, m, 15), "1300", direction="credit", category="salary", description="Primary"))
    for y, m in [(2025, 10), (2025, 11), (2025, 12), (2026, 1)]:
        evs.append(event(date(y, m, 20), "900", direction="credit", category="salary", description="Second"))
    got = _proj(evs)
    assert got == [(date(2026, 3, 15), Decimal("1300")), (date(2026, 4, 15), Decimal("1300")),
                   (date(2026, 5, 15), Decimal("1300"))]


def test_late_settlement_does_not_break_cadence():
    evs = monthly(15, [(2025, 11), (2025, 12), (2026, 1)], "9000", direction="credit", category="salary")
    evs.append(event(date(2026, 2, 15), "9000", direction="credit", category="salary", settlement=date(2026, 2, 23)))
    assert _proj(evs)[0] == (date(2026, 3, 15), Decimal("9000"))


def test_scheduled_row_counts_as_occurrence():
    first = event(date(2026, 2, 15), "6000", direction="credit", category="salary", description="Prorated salary")
    nxt = event(date(2026, 3, 15), "9000", direction="credit", category="salary", status="scheduled",
                description="Next confirmed salary")
    items, _ = build_cash_items([first, nxt], "ZAR", RD, [])
    got = [(i.on, i.amount, i.kind) for i in sorted(items + project_all(detect_series([first, nxt], RD), RD, HORIZON, items), key=lambda i: i.on)]
    assert got[0] == (date(2026, 3, 15), Decimal("9000"), "scheduled")
    assert got[1][0] == date(2026, 4, 15) and got[1][2] == "projected"


def test_foreign_salary_converted_per_occurrence():
    from buyorwait.schemas import ExchangeRate
    evs = [event(date(2026, m, 15), "100", direction="credit", category="salary", currency="USD") for m in (1, 2)]
    rates = [ExchangeRate(rate_date=date(2026, 1, 15), from_currency="USD", to_currency="ZAR", rate=Decimal("18")),
             ExchangeRate(rate_date=date(2026, 2, 15), from_currency="USD", to_currency="ZAR", rate=Decimal("17"))]
    series = detect_series(evs, RD, "ZAR", rates)
    got = project_all(series, RD, HORIZON, [])
    assert got[0].amount == Decimal("1700.00")


def _bills(dates, category="internet", description="Fibre line", **kw):
    return [event(d, "800", category=category, description=description, **kw) for d in dates]


def test_bill_paid_early_across_month_end_is_one_series():
    # due on the 1st; January's payment went out on 30 December
    evs = _bills([date(2025, 12, 1), date(2025, 12, 30), date(2026, 2, 1), date(2026, 3, 2)])
    series = [s for s in detect_series(evs, RD) if s.category == "internet"]
    assert [(s.key, s.cadence) for s in series] == [(("internet", "", "debit"), "monthly")]
    assert _proj(evs)[0] == (date(2026, 4, 2), Decimal("-800"))


def test_bill_on_31st_moving_to_1st_in_short_months_is_one_series():
    evs = _bills([date(2025, 10, 31), date(2025, 12, 1), date(2025, 12, 31), date(2026, 1, 31), date(2026, 3, 1)])
    series = [s for s in detect_series(evs, RD) if s.category == "internet"]
    assert [(s.key, s.cadence) for s in series] == [(("internet", "", "debit"), "monthly")]


def test_pay_on_1st_and_30th_stays_two_series():
    first = [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)]
    last = [date(2025, 10, 30), date(2025, 11, 30), date(2025, 12, 30), date(2026, 1, 30)]
    evs = [event(d, "4000", direction="credit", category="salary", description="Pay") for d in first + last]
    keys = sorted(s.key for s in detect_series(evs, RD) if s.category == "salary")
    assert keys == [("salary", "@day1", "credit"), ("salary", "@day30", "credit")]


def test_bills_on_1st_and_30th_in_one_category_both_project():
    first = [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)]
    last = [date(2025, 10, 30), date(2025, 11, 30), date(2025, 12, 30), date(2026, 1, 30)]
    evs = _bills(first + last, description="Utilities")
    got = [d for d, _ in _proj(evs) if d <= date(2026, 4, 2)]
    assert got == [date(2026, 3, 30), date(2026, 4, 1)]


def test_ended_bill_and_new_bill_across_month_end_are_not_merged():
    a = _bills([date(2025, 10, 1), date(2025, 11, 1), date(2025, 12, 1)], description="Old plan")
    b = _bills([date(2025, 12, 30), date(2026, 1, 30)], description="New plan")
    assert [s for s in detect_series(a + b, RD) if s.category == "internet"] == []


def test_bills_on_15th_and_28th_stay_two_series():
    months = [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]
    evs = (monthly(15, months, "300", category="utilities", description="Water")
           + monthly(28, months, "500", category="utilities", description="Power"))
    keys = sorted(s.key for s in detect_series(evs, RD) if s.category == "utilities")
    assert keys == [("utilities", "@day15", "debit"), ("utilities", "@day28", "debit")]


def _two_bills(cloud_ccy="ZAR"):
    months = [(2025, 12), (2026, 1), (2026, 2)]
    cloud = monthly(5, months, "180", category="software", description="Cloud plan", currency=cloud_ccy,
                    flexibility="stoppable")
    books = monthly(20, months, "100", category="software", description="Accounting app", flexibility="stoppable")
    return cloud, books


def test_two_regular_bills_about_15_days_apart_are_two_series():
    cloud, books = _two_bills()
    series = {s.key: s for s in detect_series(cloud + books, RD) if s.category == "software"}
    assert set(series) == {("software", "Cloud plan", "debit"), ("software", "Accounting app", "debit")}
    assert series[("software", "Cloud plan", "debit")].latest_event_id == cloud[-1].event_id
    assert series[("software", "Accounting app", "debit")].latest_event_id == books[-1].event_id
    got = sorted((d, a) for d, a in _proj(cloud + books) if d <= date(2026, 3, 31))
    assert got == [(date(2026, 3, 20), Decimal("-100"))]  # 5 March is before RD; next cloud on 5 April


def test_split_bills_keep_their_own_currency():
    cloud, books = _two_bills(cloud_ccy="USD")
    currencies = {s.description: s.events[-1].currency for s in detect_series(cloud + books, RD)
                  if s.category == "software"}
    assert currencies == {"Cloud plan": "USD", "Accounting app": "ZAR"}


def test_weekly_groceries_with_rotating_merchants_stay_one_series():
    shops = ["Corner shop", "Market", "Supermarket", "Corner shop", "Deli", "Market"]
    evs = [event(date(2026, 2, 3) + timedelta(days=7 * k), "400", category="groceries", description=shop)
           for k, shop in enumerate(shops)]
    series = [s for s in detect_series(evs, RD) if s.category == "groceries"]
    assert [(s.key, s.cadence) for s in series] == [(("groceries", "", "debit"), 7)]


def test_renamed_variable_pay_is_not_split_into_projected_income():
    rd = date(2026, 3, 13)
    amounts = ["9000", "15000", "8000", "16000", "8500", "8600"]
    evs = [event(date(2026, 1, 1) + timedelta(days=14 * k), a, direction="credit", category="salary",
                 description="ACME payroll" if k < 4 else "ACME Ltd payroll") for k, a in enumerate(amounts)]
    items = project_all(detect_series(evs, rd), rd, HORIZON, [])
    assert [i for i in items if i.category == "salary"] == []
