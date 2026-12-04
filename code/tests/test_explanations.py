from datetime import date
from decimal import Decimal

from buyorwait.explanations import explain, explain_unconfirmed, explanation_matches_fields, row_from_decision
from buyorwait.forecast import build_forecast
from buyorwait.plans import decide
from factories import b0_events, b0_profile, b0_request, full_option, monthly

B0_TEXT = ("Wait until 25 March 2026, then pay ZAR 25,000 in full. "
           "Paying sooner would put the ZAR 10,000 minimum at risk.")


def _decision(profile=None, request=None, extra=()):
    profile, request = profile or b0_profile(), request or b0_request()
    fc, series, _, _ = build_forecast(profile, request, b0_events() + list(extra), [])
    return decide(request, profile, fc, series, [full_option(request)]), request, profile


def test_b0_explanation_exact():
    d, req, prof = _decision()
    assert explain(d, req, prof) == B0_TEXT


def test_affordable_now_text():
    d, req, prof = _decision(request=b0_request(requested_amount=Decimal("941.6")))
    assert explain(d, req, prof) == ("Pay ZAR 941.60 today. This leaves at least ZAR 10,000 available "
                                     "over the next 90 days.")


def test_changes_prefix_text():
    gym = monthly(12, [(2025, 12), (2026, 1), (2026, 2)], "1500", category="gym", flexibility="stoppable",
                  description="Gym membership")
    prof = b0_profile(expense_categories_user_is_willing_to_stop=["gym"])
    d, req, prof = _decision(prof, b0_request(requested_amount=Decimal("19000"),
                                              desired_completion_date=date(2026, 3, 20)), gym)
    assert explain(d, req, prof) == ("Stop the gym membership, then pay ZAR 19,000 today. "
                                     "This leaves at least ZAR 10,000 available.")


def test_not_affordable_text():
    d, req, prof = _decision(request=b0_request(requested_amount=Decimal("90000")))
    assert explain(d, req, prof) == ("Do not make this payment by 10 April 2026. None of the available options "
                                     "keeps the ZAR 10,000 minimum protected.")


def test_unconfirmed_text():
    assert explain_unconfirmed("Outstanding telecom bill", date(2026, 3, 16)) == (
        "Not recommended: the amount of the outstanding telecom bill due 16 March 2026 could not be "
        "confirmed from the supplied evidence, so the payment's safety cannot be verified.")


def test_explanation_consistency_detects_wrong_amount():
    d, req, prof = _decision()
    row = row_from_decision(req, d, explain(d, req, prof))
    context = {"amounts": {prof.minimum_balance_to_keep, req.requested_amount}, "dates": {req.desired_completion_date}}
    assert explanation_matches_fields(row.decision_explanation, row, context) == []
    bad = row.decision_explanation.replace("25,000", "26,000")
    assert explanation_matches_fields(bad, row, context) == ["amount 26000 not in output fields"]
    bad_date = row.decision_explanation.replace("25 March", "26 March")
    assert explanation_matches_fields(bad_date, row, context) == ["date 2026-03-26 not in output fields"]


def test_not_affordable_names_method_preference_when_full_payment_would_be_safe():
    prof = b0_profile(payment_methods_user_will_consider=["installments"], max_installment_months=6)
    d, req, prof = _decision(prof)
    assert d.recommended_payment_method == "not_recommended"
    assert explain(d, req, prof) == (
        "Do not make this payment by 10 April 2026. Paying ZAR 25,000 in full would be safe from 25 March 2026, "
        "but full payment is not among the methods you will consider, and none of the options you accept "
        "keeps the ZAR 10,000 minimum protected.")


def test_not_affordable_names_late_safe_date():
    d, req, prof = _decision(request=b0_request(desired_completion_date=date(2026, 3, 20)))
    assert explain(d, req, prof) == (
        "Do not make this payment by 20 March 2026. Paying ZAR 25,000 in full only becomes safe on "
        "25 March 2026, after this deadline, and none of the available options keeps the ZAR 10,000 "
        "minimum protected.")
