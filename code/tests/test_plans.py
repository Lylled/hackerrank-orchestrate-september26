from datetime import date
from decimal import Decimal

from buyorwait.forecast import Forecast, build_forecast
from buyorwait.plans import decide, eligible_installment_options
from factories import b0_events, b0_profile, b0_request, event, full_option, installment_option, monthly

RD = date(2026, 3, 10)


def _decide(profile=None, request=None, extra=(), options=None, events=None):
    profile = profile or b0_profile()
    request = request or b0_request()
    evs = (b0_events() if events is None else events) + list(extra)
    fc, series, _, _ = build_forecast(profile, request, evs, [])
    return decide(request, profile, fc, series, options if options is not None else [full_option(request)])


def test_b0_decision():
    d = _decide()
    assert (d.amount_safe_to_pay, d.affordability_status, d.recommended_payment_method) == (
        Decimal("20000"), "affordable_later", "wait")
    assert d.payment_plan == "2026-03-25:25000"
    assert d.earliest_date_for_full_payment == date(2026, 3, 25)
    assert d.spending_changes_needed == "none"


def test_affordable_now_when_full_safe():
    d = _decide(request=b0_request(requested_amount=Decimal("15000")))
    assert (d.affordability_status, d.recommended_payment_method, d.payment_plan) == (
        "affordable_now", "full_payment", "2026-03-10:15000")
    assert d.earliest_date_for_full_payment == RD


def test_partial_payment_two_payments_sum():
    profile = b0_profile(payment_methods_user_will_consider=["full_payment", "partial_payment"])
    d = _decide(profile, b0_request(allows_partial_payment=True))
    assert (d.affordability_status, d.recommended_payment_method) == ("affordable_with_plan", "partial_payment")
    assert d.payment_plan == "2026-03-10:20000|2026-03-25:5000"


def test_partial_not_allowed_flag_respected():
    profile = b0_profile(payment_methods_user_will_consider=["full_payment", "partial_payment"])
    d = _decide(profile, b0_request(allows_partial_payment=False))
    assert d.recommended_payment_method == "wait"


def test_installments_match_option_exactly():
    profile = b0_profile(payment_methods_user_will_consider=["installments"], max_installment_months=3)
    req = b0_request()
    opt = installment_option(req, "opt_2", "8500", 3, date(2026, 3, 12), every=14)
    d = _decide(profile, req, options=[full_option(req), opt])
    assert (d.affordability_status, d.recommended_payment_method) == ("affordable_with_plan", "installments")
    assert d.payment_plan == "2026-03-12:8500|2026-03-26:8500|2026-04-09:8500"
    assert d.earliest_date_for_full_payment == date(2026, 3, 25)  # capacity ignores preferences


def test_max_installment_months_excludes_option():
    profile = b0_profile(payment_methods_user_will_consider=["installments"], max_installment_months=1)
    req = b0_request()
    opt = installment_option(req, "opt_2", "8500", 3, date(2026, 3, 12), every=14)  # 42 days > 1 month
    d = _decide(profile, req, options=[opt])
    assert d.recommended_payment_method == "not_recommended"


def _eligible_ids(n: int, every: int, max_months: int) -> list[str]:
    profile = b0_profile(payment_methods_user_will_consider=["installments"], max_installment_months=max_months)
    req = b0_request()
    opt = installment_option(req, "opt_m", "1000", n, date(2026, 3, 12), every=every)
    return [o.payment_option_id for o in eligible_installment_options([opt], profile)]


def test_monthly_31_day_schedule_counts_its_number_of_payments():
    # One payment per calendar month counts as that many months (31-day month, owner decision).
    assert _eligible_ids(3, 31, 3) == ["opt_m"]
    assert _eligible_ids(6, 31, 6) == ["opt_m"]


def test_longer_31_day_schedule_exceeds_limit():
    assert _eligible_ids(4, 31, 3) == []


def test_four_weekly_schedule_within_limit():
    assert _eligible_ids(3, 28, 3) == ["opt_m"]


def test_blank_max_months_excludes_installments():
    profile = b0_profile(payment_methods_user_will_consider=["installments"], max_installment_months=None)
    req = b0_request()
    d = _decide(profile, req, options=[installment_option(req, "opt_2", "8500", 3, date(2026, 3, 12), every=14)])
    assert d.recommended_payment_method == "not_recommended"


def test_installments_must_finish_by_deadline():
    profile = b0_profile(payment_methods_user_will_consider=["installments"], max_installment_months=6)
    req = b0_request()
    late = installment_option(req, "opt_2", "5000", 5, date(2026, 3, 12), every=30)  # last 2026-07-10
    d = _decide(profile, req, options=[late])
    assert d.recommended_payment_method == "not_recommended"


def test_ranking_prefers_no_changes_then_lower_total():
    profile = b0_profile(payment_methods_user_will_consider=["installments"], max_installment_months=3)
    req = b0_request()
    cheap = installment_option(req, "opt_9", "8400", 3, date(2026, 3, 12), every=14)
    dear = installment_option(req, "opt_2", "8500", 3, date(2026, 3, 12), every=14)
    d = _decide(profile, req, options=[dear, cheap])
    assert d.plan.option_id == "opt_9"


def _gym_and_dining():
    gym = monthly(12, [(2025, 12), (2026, 1), (2026, 2)], "1500", category="gym", flexibility="stoppable",
                  description="Gym membership")
    dining = monthly(14, [(2025, 12), (2026, 1), (2026, 2)], "1200", category="dining", flexibility="reducible",
                     minimum_allowed="200", description="Takeaway")
    return gym, dining


def test_spending_change_selection_od1():
    gym, dining = _gym_and_dining()
    profile = b0_profile(expense_categories_user_is_willing_to_stop=["gym"],
                         expense_categories_user_is_willing_to_reduce=["dining"])
    # max today without changes: 30,000 - 1,500 - 1,200 - 10,000 = 17,300 < 18,000
    req = b0_request(requested_amount=Decimal("18000"), desired_completion_date=date(2026, 3, 20))
    d = _decide(profile, req, extra=gym + dining)
    assert d.recommended_payment_method == "full_payment"
    assert d.affordability_status == "affordable_with_plan"
    # one change is enough; the smaller total reduction (dining 3 x 1000 < gym 3 x 1500) wins
    assert d.spending_changes_needed == f"reduce_to:{dining[-1].event_id}:200"


def test_protected_or_unlisted_category_never_changed():
    gym, dining = _gym_and_dining()
    profile = b0_profile(expense_categories_to_protect=["rent", "gym"],
                         expense_categories_user_is_willing_to_stop=["gym"])
    req = b0_request(requested_amount=Decimal("18000"), desired_completion_date=date(2026, 3, 20))
    d = _decide(profile, req, extra=gym + dining)
    assert d.spending_changes_needed == "none"
    assert d.recommended_payment_method == "not_recommended"


def test_stop_and_reduce_never_same_event():
    gym = monthly(12, [(2025, 12), (2026, 1), (2026, 2)], "4000", category="gym",
                  flexibility="reducible_or_stoppable", minimum_allowed="100")
    profile = b0_profile(expense_categories_user_is_willing_to_stop=["gym"],
                         expense_categories_user_is_willing_to_reduce=["gym"])
    req = b0_request(requested_amount=Decimal("17000"), desired_completion_date=date(2026, 3, 20))
    d = _decide(profile, req, extra=gym)
    assert d.spending_changes_needed != "none"
    ids = [part.split(":")[1] for part in d.spending_changes_needed.split("|")]
    assert len(ids) == len(set(ids))


def test_all_options_ineligible_falls_back():
    profile = b0_profile(payment_methods_user_will_consider=["installments"], max_installment_months=None)
    req = b0_request()
    d = _decide(profile, req, options=[full_option(req)])
    assert (d.affordability_status, d.recommended_payment_method, d.payment_plan) == (
        "not_affordable", "not_recommended", "none")
    assert d.amount_safe_to_pay == Decimal("20000")


def _ec10_decision():
    evs = [e for e in b0_events() if e.category == "rent"]
    evs.append(event(date(2026, 2, 25), "12000", direction="credit", category="salary"))
    return _decide(events=evs)


def test_ec10_not_affordable():
    d = _ec10_decision()
    assert (d.affordability_status, d.recommended_payment_method) == ("not_affordable", "not_recommended")
    assert d.earliest_date_for_full_payment is None and d.payment_plan == "none"


def test_ec10_amount_safe_owner_expected():
    """Owner corrected 2026-12-04: three projected rent debits (04-01, 05-01, 06-01) and no salary
    leave 30,000 - 15,000 - 10,000 = 5,000 safe today."""
    assert _ec10_decision().amount_safe_to_pay == Decimal("5000")


def test_amount_safe_capped_at_request():
    d = _decide(request=b0_request(requested_amount=Decimal("100")))
    assert d.amount_safe_to_pay == Decimal("100")


def test_forecast_type_used():
    assert Forecast(Decimal(1), Decimal(0), RD).horizon_end == date(2026, 6, 7)


def _eur_rates(*days: date, rate: str = "20"):
    from buyorwait.schemas import ExchangeRate
    return [ExchangeRate(rate_date=d, from_currency="EUR", to_currency="ZAR", rate=Decimal(rate)) for d in days]


EUR_DAYS = (date(2025, 12, 14), date(2026, 1, 14), date(2026, 2, 14))


def _eur_dining():
    return monthly(14, [(2025, 12), (2026, 1), (2026, 2)], "60", category="dining", flexibility="reducible",
                   minimum_allowed="10", description="Takeaway", currency="EUR")


def test_foreign_reduce_to_uses_home_amount_in_forecast_and_event_amount_in_output():
    from buyorwait.explanations import explain
    from buyorwait.forecast import build_forecast as bf
    dining = _eur_dining()
    profile = b0_profile(expense_categories_user_is_willing_to_reduce=["dining"])
    # 60 EUR = 1,200 ZAR per month; reduced to 10 EUR = 200 ZAR. Max today without changes:
    # 30,000 - 1,200 - 10,000 = 18,800 < 19,500; with the reduction 19,800.
    req = b0_request(requested_amount=Decimal("19500"), desired_completion_date=date(2026, 3, 20))
    fc, series, _, _ = bf(profile, req, b0_events() + dining, _eur_rates(*EUR_DAYS))
    d = decide(req, profile, fc, series, [full_option(req)])
    assert (d.recommended_payment_method, d.affordability_status) == ("full_payment", "affordable_with_plan")
    assert d.spending_changes_needed == f"reduce_to:{dining[-1].event_id}:10"
    assert d.plan.changes[0].new_amount_home == Decimal("200")
    assert "EUR 10" in explain(d, req, profile)


def test_reduce_to_reduction_is_measured_in_home_currency():
    from buyorwait.forecast import build_forecast as bf
    from buyorwait.plans import _reduction, change_candidates
    profile = b0_profile(expense_categories_user_is_willing_to_reduce=["dining"])
    fc, series, _, _ = bf(profile, b0_request(), b0_events() + _eur_dining(), _eur_rates(*EUR_DAYS))
    (change,) = change_candidates(series, profile)
    assert _reduction(change, fc) == Decimal("3000")  # 3 projected occurrences x (1,200 - 200)


def test_no_reduce_to_without_a_rate_for_the_minimum():
    from buyorwait.forecast import build_forecast as bf
    from buyorwait.plans import change_candidates
    profile = b0_profile(expense_categories_user_is_willing_to_reduce=["dining"])
    fc, series, _, _ = bf(profile, b0_request(), b0_events() + _eur_dining(), _eur_rates(*EUR_DAYS[:2]))
    assert [c.action for c in change_candidates(series, profile)] == []


def test_minimum_allowed_unchanged_without_home_currency():
    from buyorwait.recurrence import detect_series
    dining = monthly(14, [(2025, 12), (2026, 1), (2026, 2)], "1200", category="dining", flexibility="reducible",
                     minimum_allowed="200")
    (s,) = [s for s in detect_series(dining, RD) if s.category == "dining"]
    assert s.minimum_allowed_home == Decimal("200")
