from datetime import date, datetime, timezone
from decimal import Decimal

from buyorwait.cash_state import CashItem, UnknownAmount, build_cash_items
from buyorwait.evidence_application import apply_evidence
from buyorwait.recurrence import detect_series
from buyorwait.schemas import EvidenceFact, ImageFact, ImageRef, Message
from factories import b0_events, b0_request

REQUEST = b0_request()  # request_date 2026-03-10; salary 12000 on the 25th; rent 5000 on the 1st


def fact(change_type, **kw):
    values = dict(subject_category=None, counterparty=None, event_id=None, new_amount=None, percent_change=None,
                  currency=None, effective_date=None, is_unverified_claim=False,
                  requests_payment_from_user=False, confidence="high")
    values.update(kw)
    return EvidenceFact(change_type=change_type, **values)


def msg(day=1, related=None, mid="message_1"):
    return Message(message_id=mid, user_id="user_t", request_id=None, related_event_id=related,
                   sent_at=datetime(2026, 3, day, 9, tzinfo=timezone.utc), source_type="employer", message_text="x")


def image_fact(total, due=None, after=None, currency="ZAR"):
    return ImageFact(total_amount=Decimal(total), currency=currency, document_date=None, due_date=due,
                     amount_after_due_date=None if after is None else Decimal(after), balance_due=None,
                     document_type="bill", legible=True, visible_text="Telecom bill")


def image(related):
    return ImageRef(image_id="image_1", user_id="user_t", request_id=None, related_event_id=related)


def _run(facts, items=None, unknowns=None, events=None, request=REQUEST):
    events = events if events is not None else b0_events()
    base_items, base_unknowns = build_cash_items(events, "ZAR", request.request_date, [])
    series = detect_series(events, request.request_date, "ZAR", [])
    out, _, left, notes = apply_evidence(base_items + (items or []), series, base_unknowns + (unknowns or []),
                                         facts, request, "ZAR", [], {e.event_id: e for e in events})
    return out, left, notes


def _amounts(items, category, credit=True):
    return {i.on: i.amount for i in items if i.category == category and (i.amount > 0) == credit}


def test_no_evidence_equals_plain_projection():
    out, _, _ = _run([])
    assert _amounts(out, "salary") == {date(2026, 3, 25): 12000, date(2026, 4, 25): 12000, date(2026, 5, 25): 12000}


def test_ec09_late_fee_by_due_date():
    bill = image_fact("704.05", due=date(2026, 3, 12), after="822.05")
    on_time, _, _ = _run([(image("ev_bill"), bill)],
                         unknowns=[UnknownAmount("ev_bill", "blank_amount", date(2026, 3, 12), "Telecom bill")])
    late, _, _ = _run([(image("ev_bill"), bill)],
                      unknowns=[UnknownAmount("ev_bill", "blank_amount", date(2026, 3, 13), "Telecom bill")])
    assert [i.amount for i in on_time if i.event_id == "ev_bill"] == [Decimal("-704.05")]
    assert [i.amount for i in late if i.event_id == "ev_bill"] == [Decimal("-822.05")]


def test_image_fills_unknown_amount():
    unknown = UnknownAmount("ev_bill", "blank_amount", date(2026, 3, 20), "Water bill")
    out, left, _ = _run([(image("ev_bill"), image_fact("310"))], unknowns=[unknown])
    assert left == []
    assert [(i.on, i.amount) for i in out if i.event_id == "ev_bill"] == [(date(2026, 3, 20), Decimal("-310"))]


def test_flagged_claim_never_adds_money():
    prize = fact("new_income_confirmed", subject_category="windfall", new_amount=Decimal("50000"), currency="ZAR",
                 effective_date=date(2026, 3, 15), is_unverified_claim=True)
    gym = CashItem(date(2026, 3, 20), Decimal("-800"), "ev_gym", "scheduled", "fitness", "Gym")
    fee_waiver = fact("cancellation", event_id="ev_gym", requests_payment_from_user=True)
    out, _, notes = _run([(msg(), prize), (msg(related="ev_gym"), fee_waiver)], items=[gym])
    assert not any(i.amount > 0 and i.category == "windfall" for i in out)
    assert any(i.event_id == "ev_gym" for i in out)
    assert len(notes) == 2


def test_salary_amendment_changes_projection():
    raise_ = fact("amount_change", subject_category="salary", new_amount=Decimal("15000"), currency="ZAR",
                  effective_date=date(2026, 4, 20))
    out, _, _ = _run([(msg(), raise_)])
    assert _amounts(out, "salary") == {date(2026, 3, 25): 12000, date(2026, 4, 25): 15000, date(2026, 5, 25): 15000}


def test_low_confidence_raise_ignored_but_cut_applied():
    raise_ = fact("amount_change", subject_category="salary", new_amount=Decimal("15000"), confidence="low")
    cut = fact("amount_change", subject_category="salary", new_amount=Decimal("9000"), confidence="low")
    assert set(_amounts(_run([(msg(), raise_)])[0], "salary").values()) == {12000}
    assert set(_amounts(_run([(msg(), cut)])[0], "salary").values()) == {9000}


def test_percent_change_on_rent():
    rise = fact("amount_change", subject_category="rent", percent_change=Decimal("12"))
    out, _, _ = _run([(msg(), rise)])
    assert set(_amounts(out, "rent", credit=False).values()) == {Decimal("-5600.00")}


def test_income_ended_stops_salary():
    ended = fact("income_ended", subject_category="salary", effective_date=date(2026, 4, 1))
    out, _, _ = _run([(msg(), ended)])
    assert _amounts(out, "salary") == {date(2026, 3, 25): 12000}


def test_cancellation_removes_scheduled_debit():
    gym = CashItem(date(2026, 3, 20), Decimal("-800"), "ev_gym", "scheduled", "fitness", "Gym")
    out, _, _ = _run([(msg(related="ev_gym"), fact("cancellation", event_id="ev_gym"))], items=[gym])
    assert not any(i.event_id == "ev_gym" for i in out)


def test_newer_message_wins():
    gym = CashItem(date(2026, 3, 20), Decimal("-800"), "ev_gym", "scheduled", "fitness", "Gym")
    old = (msg(day=2, related="ev_gym", mid="m_old"), fact("amount_change", event_id="ev_gym", new_amount=Decimal("900")))
    new = (msg(day=5, related="ev_gym", mid="m_new"), fact("amount_change", event_id="ev_gym", new_amount=Decimal("950")))
    out, _, _ = _run([new, old], items=[gym])
    assert [i.amount for i in out if i.event_id == "ev_gym"] == [Decimal("-950")]


def test_salary_date_change_moves_next_payday():
    moved = fact("date_change", subject_category="salary", effective_date=date(2026, 3, 30))
    out, _, _ = _run([(msg(), moved)])
    assert _amounts(out, "salary") == {date(2026, 3, 30): 12000, date(2026, 4, 25): 12000, date(2026, 5, 25): 12000}


def test_confirmed_new_income_added_once():
    first = fact("new_income_confirmed", subject_category="salary", new_amount=Decimal("1661"), currency="ZAR",
                 effective_date=date(2026, 3, 15))
    out, _, _ = _run([(msg(), first)], events=[])
    assert _amounts(out, "salary") == {date(2026, 3, 15): 1661}


def test_message_sent_after_request_date_ignored():
    late = Message(message_id="m", user_id="user_t", request_id=None, related_event_id=None,
                   sent_at=datetime(2026, 3, 11, tzinfo=timezone.utc), source_type="employer", message_text="x")
    ended = fact("income_ended", subject_category="salary", effective_date=date(2026, 4, 1))
    out, _, _ = _run([(late, ended)])
    assert len(_amounts(out, "salary")) == 3


def test_image_filled_salary_not_projected_twice():
    from factories import event
    payday = event(date(2026, 3, 25), None, direction="credit", status="scheduled", category="salary",
                   description="Salary deposit", event_id="ev_pay")
    payslip = image_fact("12500")
    out, left, _ = _run([(image("ev_pay"), payslip)], events=b0_events() + [payday])
    assert left == []
    assert _amounts(out, "salary") == {date(2026, 3, 25): 12500, date(2026, 4, 25): 12000, date(2026, 5, 25): 12000}


def test_stated_total_salary_across_two_incomes_is_the_category_total():
    from factories import monthly
    second = monthly(5, [(2025, 12), (2026, 1), (2026, 2), (2026, 3)], "3000", direction="credit",
                     category="salary", description="Second job")
    remaining = fact("amount_change", subject_category="salary", new_amount=Decimal("12000"), confidence="low")
    out, _, _ = _run([(msg(), remaining)], events=b0_events() + second)
    assert _amounts(out, "salary") == {date(2026, 3, 25): 12000, date(2026, 4, 25): 12000, date(2026, 5, 25): 12000}


def test_duplicate_notes_collapsed():
    raise_ = fact("amount_change", subject_category="salary", new_amount=Decimal("99000"), confidence="low")
    from factories import monthly
    second = monthly(5, [(2025, 12), (2026, 1), (2026, 2), (2026, 3)], "3000", direction="credit",
                     category="salary", description="Second job")
    _, _, notes = _run([(msg(), raise_)], events=b0_events() + second)
    assert len(notes) == 1


def _usd_rate(on: date, rate: str = "18") -> "ExchangeRate":
    from buyorwait.schemas import ExchangeRate
    return ExchangeRate(rate_date=on, from_currency="USD", to_currency="ZAR", rate=Decimal(rate))


def _run_with_rates(facts, events, rates):
    base_items, base_unknowns = build_cash_items(events, "ZAR", REQUEST.request_date, rates)
    series = detect_series(events, REQUEST.request_date, "ZAR", rates)
    out, _, left, notes = apply_evidence(base_items, series, base_unknowns, facts, REQUEST, "ZAR", rates,
                                         {e.event_id: e for e in events})
    return out, series, left, notes


def test_image_without_currency_uses_the_event_currency():
    from factories import event
    bill = event(date(2026, 3, 20), None, status="scheduled", category="software", currency="USD",
                 event_id="ev_usd")
    out, _, left, _ = _run_with_rates([(image("ev_usd"), image_fact("50", currency=None))],
                                      b0_events() + [bill], [_usd_rate(date(2026, 3, 20))])
    assert left == []
    assert [i.amount for i in out if i.event_id == "ev_usd"] == [Decimal("-900")]


def test_pending_debit_image_converts_at_settlement_date_rate():
    from factories import event
    bill = event(date(2026, 3, 8), None, status="pending", category="software", currency="USD",
                 settlement=date(2026, 3, 20), event_id="ev_pend")
    out, _, left, _ = _run_with_rates([(image("ev_pend"), image_fact("50", currency="USD"))],
                                      b0_events() + [bill], [_usd_rate(date(2026, 3, 20))])
    assert left == []
    assert [(i.on, i.amount) for i in out if i.event_id == "ev_pend"] == [(REQUEST.request_date, Decimal("-900"))]


def test_series_image_without_currency_uses_the_event_currency():
    from factories import monthly, event
    subs = monthly(5, [(2025, 12), (2026, 1)], "10", category="software", currency="USD",
                   description="Cloud plan")
    blank = event(date(2026, 2, 5), None, category="software", currency="USD", description="Cloud plan",
                  event_id="ev_feb")
    rates = [_usd_rate(d) for d in (date(2025, 12, 5), date(2026, 1, 5), date(2026, 2, 5))]
    _, series, _, notes = _run_with_rates([(image("ev_feb"), image_fact("10", currency=None))],
                                          b0_events() + subs + [blank], rates)
    cloud = next(s for s in series if s.category == "software")
    assert cloud.home_amounts["ev_feb"] == Decimal("180")
    assert not any("None" in n for n in notes)


def _eur_subscription():
    from factories import monthly
    return monthly(15, [(2025, 12), (2026, 1), (2026, 2)], "10", category="streaming", currency="EUR",
                   description="Video streaming")


def _eur_rates(days):
    from buyorwait.schemas import ExchangeRate
    return [ExchangeRate(rate_date=d, from_currency="EUR", to_currency="ZAR", rate=Decimal("20")) for d in days]


EUR_DAYS = [date(2025, 12, 15), date(2026, 1, 15), date(2026, 2, 15)]


def _forecast(events, rates, facts=()):
    from buyorwait.forecast import build_forecast
    from factories import b0_profile
    return build_forecast(b0_profile(), REQUEST, events, rates, list(facts))


def test_foreign_series_with_rates_is_projected():
    fc, _, unknowns, notes = _forecast(b0_events() + _eur_subscription(), _eur_rates(EUR_DAYS))
    assert _amounts(fc.items, "streaming", credit=False) == {
        date(2026, 3, 15): -200, date(2026, 4, 15): -200, date(2026, 5, 15): -200}
    assert unknowns == [] and notes == []


def test_foreign_series_without_any_rate_becomes_unknown_amounts():
    subs = _eur_subscription()
    fc, _, unknowns, notes = _forecast(b0_events() + subs, [])
    assert _amounts(fc.items, "streaming", credit=False) == {}
    assert [(u.event_id, u.on, u.reason, u.projected) for u in unknowns] == [
        (subs[-1].event_id, d, "no_exchange_rate", True)
        for d in (date(2026, 3, 15), date(2026, 4, 15), date(2026, 5, 15))]
    assert sorted(n.split(":")[0] for n in notes) == sorted(e.event_id for e in subs)
    assert all("past amount not used" in n for n in notes)


def test_foreign_series_with_one_rate_missing_uses_the_others():
    subs = _eur_subscription()
    fc, _, unknowns, notes = _forecast(b0_events() + subs, _eur_rates(EUR_DAYS[:2]))
    assert _amounts(fc.items, "streaming", credit=False)[date(2026, 3, 15)] == -200
    assert unknowns == []
    assert [n.split(":")[0] for n in notes] == [subs[-1].event_id]


def test_cancelled_series_without_rate_is_not_unknown():
    cancel = fact("cancellation", subject_category="streaming", effective_date=date(2026, 3, 12))
    _, _, unknowns, _ = _forecast(b0_events() + _eur_subscription(), [], facts=[(msg(), cancel)])
    assert unknowns == []


def test_image_filled_row_is_not_reported_as_unused():
    from factories import event
    subs = _eur_subscription()
    blank = event(date(2026, 2, 15), None, category="streaming", currency="EUR", description="Video streaming",
                  event_id="ev_blank")
    subs = subs[:2] + [blank]
    _, _, unknowns, notes = _forecast(b0_events() + subs, [], facts=[(image("ev_blank"), image_fact("200"))])
    assert unknowns == []  # the ZAR image amount prices the series
    assert sorted(n.split(":")[0] for n in notes) == sorted(e.event_id for e in subs[:2])


def test_future_scheduled_row_without_rate_gets_no_past_amount_note():
    from factories import event
    subs = _eur_subscription()
    sched = event(date(2026, 3, 15), "10", status="scheduled", category="streaming", currency="EUR",
                  description="Video streaming", event_id="ev_sched")
    fc, series, unknowns, notes = _forecast(b0_events() + subs + [sched], _eur_rates(EUR_DAYS),
                                            facts=[(image("ev_sched"), image_fact("200"))])
    streaming = next(s for s in series if s.category == "streaming")
    assert "ev_sched" in streaming.unconverted_event_ids  # the row is part of the detected series
    assert unknowns == []
    assert not any(n.startswith("ev_sched") for n in notes)


def test_scheduled_row_due_on_request_date_gets_no_past_amount_note():
    from buyorwait.forecast import build_forecast
    from factories import b0_profile, event
    request = b0_request(request_date=date(2026, 3, 15))
    subs = _eur_subscription()
    sched = event(request.request_date, "10", status="scheduled", category="streaming", currency="EUR",
                  description="Video streaming", event_id="ev_today")
    _, series, _, notes = build_forecast(b0_profile(), request, b0_events() + subs + [sched], _eur_rates(EUR_DAYS))
    assert "ev_today" in next(s for s in series if s.category == "streaming").unconverted_event_ids
    assert not any(n.startswith("ev_today") for n in notes)


def _rates(ccy: str, rate: str, days):
    from buyorwait.schemas import ExchangeRate
    return [ExchangeRate(rate_date=d, from_currency=ccy, to_currency="ZAR", rate=Decimal(rate)) for d in days]


def _projected(out, category, credit=False):
    return {i.on: i.amount for i in out if i.category == category and (i.amount > 0) == credit and i.kind == "projected"}


USD_DAYS = [date(2025, 12, 5), date(2026, 1, 5), date(2026, 2, 5)]


def _usd_cloud():
    from factories import monthly
    return monthly(5, [(2025, 12), (2026, 1), (2026, 2)], "10", category="software", currency="USD",
                   description="Cloud plan")


def test_currency_less_series_amendment_uses_the_series_currency():
    change = fact("amount_change", subject_category="software", new_amount=Decimal("12"),
                  effective_date=date(2026, 3, 1))
    out, _, _, _ = _run_with_rates([(msg(), change)], b0_events() + _usd_cloud(), _rates("USD", "18", USD_DAYS))
    assert set(_projected(out, "software").values()) == {Decimal("-216")}


def test_currency_less_item_change_uses_the_event_currency_at_settlement():
    from factories import event
    bill = event(date(2026, 3, 8), "50", status="pending", category="software", currency="USD",
                 settlement=date(2026, 3, 20), event_id="ev_usd")
    change = fact("amount_change", event_id="ev_usd", new_amount=Decimal("60"))
    out, _, _, _ = _run_with_rates([(msg(related="ev_usd"), change)], b0_events() + [bill],
                                   _rates("USD", "18", [date(2026, 3, 20)]))
    assert [(i.on, i.amount) for i in out if i.event_id == "ev_usd"] == [(REQUEST.request_date, Decimal("-1080"))]


def test_currency_less_income_total_across_currencies_takes_the_lowest_reading():
    from factories import monthly
    idr = monthly(5, [(2025, 12), (2026, 1), (2026, 2)], "9000000", direction="credit", category="salary",
                  currency="IDR", description="Contract pay")
    total = fact("amount_change", subject_category="salary", new_amount=Decimal("15000000"),
                 effective_date=date(2026, 3, 1))
    out, _, _, _ = _run_with_rates([(msg(), total)], b0_events() + idr, _rates("IDR", "0.001", USD_DAYS))
    # read as IDR: 15,000 ZAR (lowest); read as ZAR it would be 15,000,000
    assert _projected(out, "salary", credit=True) == {date(2026, 3, 25): Decimal("15000"),
                                                     date(2026, 4, 25): Decimal("15000"),
                                                     date(2026, 5, 25): Decimal("15000")}


def test_currency_less_change_over_several_debit_currencies_takes_the_highest_reading():
    from factories import monthly
    local = monthly(12, [(2025, 12), (2026, 1), (2026, 2)], "100", category="software", description="Accounting app")
    change = fact("amount_change", subject_category="software", new_amount=Decimal("120"),
                  effective_date=date(2026, 3, 1))
    out, _, _, _ = _run_with_rates([(msg(), change)], b0_events() + _usd_cloud() + local,
                                   _rates("USD", "18", USD_DAYS))
    assert set(_projected(out, "software").values()) == {Decimal("-2160")}


def test_currency_less_new_expense_stays_in_home_currency():
    new = fact("new_recurring_expense", subject_category="insurance", new_amount=Decimal("300"),
               effective_date=date(2026, 3, 20))
    out, _, _, _ = _run_with_rates([(msg(), new)], b0_events(), [])
    assert {i.amount for i in out if i.category == "insurance"} == {Decimal("-300")}


def test_currency_less_confirmed_income_uses_the_replaced_income_currency():
    from factories import monthly
    rent = [e for e in b0_events() if e.category == "rent"]
    usd_pay = monthly(25, [(2025, 12), (2026, 1), (2026, 2)], "1000", direction="credit", category="salary",
                      currency="USD", description="Remote salary")
    confirmed = fact("new_income_confirmed", subject_category="salary", new_amount=Decimal("1100"),
                     effective_date=date(2026, 3, 25))
    days = [date(2025, 12, 25), date(2026, 1, 25), date(2026, 2, 25)]
    out, _, _, _ = _run_with_rates([(msg(), confirmed)], rent + usd_pay, _rates("USD", "18", days))
    assert {i.on: i.amount for i in out if i.amount > 0 and i.on == date(2026, 3, 25)} == {
        date(2026, 3, 25): Decimal("19800")}


def test_fact_naming_a_one_off_event_reads_the_amount_in_that_events_currency():
    from factories import event, monthly
    local = monthly(12, [(2025, 12), (2026, 1), (2026, 2)], "100", category="software", description="Accounting app")
    one_off = event(date(2026, 2, 5), "40", category="software", currency="USD", description="Plugin",
                    event_id="ev_plugin")
    change = fact("amount_change", event_id="ev_plugin", subject_category="software", new_amount=Decimal("120"),
                  effective_date=date(2026, 3, 1))
    out, _, _, _ = _run_with_rates([(msg(related="ev_plugin"), change)], b0_events() + local + [one_off],
                                   _rates("USD", "18", [date(2026, 2, 5)]))
    assert set(_projected(out, "software").values()) == {Decimal("-2160")}


def test_message_amount_without_a_rate_is_not_applied_and_noted_once():
    from factories import monthly
    local = monthly(12, [(2025, 12), (2026, 1), (2026, 2)], "100", category="software", description="Accounting app")
    change = fact("amount_change", subject_category="software", new_amount=Decimal("500"),
                  effective_date=date(2026, 3, 1))
    out, _, _, notes = _run_with_rates([(msg(), change)], b0_events() + _usd_cloud() + local,
                                       _rates("USD", "18", USD_DAYS[:2]))  # no rate for the latest cloud row
    assert set(_projected(out, "software").values()) == {Decimal("-180"), Decimal("-100")}  # both unchanged
    assert len([n for n in notes if "evidence not applied" in n]) == 1


def test_currency_less_amendment_on_one_split_bill_uses_that_bills_currency():
    from factories import monthly
    months = [(2025, 12), (2026, 1), (2026, 2)]
    cloud = monthly(5, months, "10", category="software", description="Cloud plan", currency="USD")
    books = monthly(20, months, "100", category="software", description="Accounting app")
    change = fact("amount_change", event_id=cloud[-1].event_id, new_amount=Decimal("12"),
                  effective_date=date(2026, 3, 1))
    out, _, _, _ = _run_with_rates([(msg(related=cloud[-1].event_id), change)], b0_events() + cloud + books,
                                   _rates("USD", "18", USD_DAYS))
    projected = _projected(out, "software")
    assert projected[date(2026, 4, 5)] == Decimal("-216") and projected[date(2026, 3, 20)] == Decimal("-100")


def test_confirmed_income_linked_to_an_event_uses_its_currency_when_nothing_matches():
    from factories import event
    # only salary counts as confirmed income; this one is linked to a one-off USD pay row
    pay_row = event(date(2026, 2, 15), "500", direction="credit", status="settled", category="salary",
                    currency="USD", description="Contract pay", event_id="ev_contract")
    confirmed = fact("new_income_confirmed", event_id="ev_contract", subject_category="salary",
                     new_amount=Decimal("600"), effective_date=date(2026, 4, 15))
    out, _, _, _ = _run_with_rates([(msg(), confirmed)], b0_events() + [pay_row],
                                   _rates("USD", "18", [date(2026, 2, 15)]))
    assert [(i.on, i.amount) for i in out if i.kind == "evidence"] == [(date(2026, 4, 15), Decimal("10800"))]


def test_named_one_off_in_another_currency_takes_the_safer_income_reading():
    from factories import event
    bonus = event(date(2026, 2, 10), "500", direction="credit", category="salary", currency="USD",
                  description="Signing bonus", event_id="ev_bonus")
    change = fact("amount_change", event_id="ev_bonus", subject_category="salary", new_amount=Decimal("13000"),
                  effective_date=date(2026, 3, 1))
    out, _, _, _ = _run_with_rates([(msg(related="ev_bonus"), change)], b0_events() + [bonus],
                                   _rates("USD", "18", [date(2026, 2, 10)]))
    assert set(_projected(out, "salary", credit=True).values()) == {Decimal("13000")}  # not 234,000


def test_overdue_scheduled_row_without_rate_gets_no_past_amount_note():
    from factories import event
    subs = _eur_subscription()
    overdue = event(date(2026, 3, 1), "10", status="scheduled", category="streaming", currency="EUR",
                    description="Video streaming", event_id="ev_overdue")
    _, _, unknowns, notes = _forecast(b0_events() + subs + [overdue], _eur_rates(EUR_DAYS))
    assert ("ev_overdue", REQUEST.request_date) in [(u.event_id, u.on) for u in unknowns]
    assert not any(n.startswith("ev_overdue") for n in notes)


def test_approved_invoice_awaiting_settlement_is_not_counted():
    # spec: pending credits and commissions do not count until they settle; only salary is confirmed income
    invoice = fact("new_income_confirmed", new_amount=Decimal("15200"), effective_date=date(2026, 3, 20))
    out, _, notes = _run([(msg(), invoice)])
    assert not any(i.kind == "evidence" for i in out)
    assert any("not counted until it settles" in n for n in notes)


def test_confirmed_salary_is_still_counted():
    confirmed = fact("new_income_confirmed", subject_category="salary", new_amount=Decimal("12500"),
                     effective_date=date(2026, 3, 25))
    out, _, _ = _run([(msg(), confirmed)])
    assert _amounts(out, "salary")[date(2026, 3, 25)] == Decimal("12500")


def test_income_ended_with_a_remaining_amount_is_the_category_total():
    from factories import monthly
    second = monthly(5, [(2025, 12), (2026, 1), (2026, 2), (2026, 3)], "3000", direction="credit",
                     category="salary", description="Second job")
    remaining = fact("income_ended", subject_category="salary", new_amount=Decimal("12000"), confidence="low")
    out, _, _ = _run([(msg(), remaining)], events=b0_events() + second)
    assert _amounts(out, "salary") == {date(2026, 3, 25): 12000, date(2026, 4, 25): 12000, date(2026, 5, 25): 12000}
