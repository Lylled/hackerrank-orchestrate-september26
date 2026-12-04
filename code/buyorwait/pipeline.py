"""Per-request orchestration: load -> forecast -> decide -> explain -> validate -> write.
One bad request never breaks the run: it gets a fallback row and a review entry."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from buyorwait import config
from buyorwait.data_loading import Dataset, load_dataset
from buyorwait.explanations import explain, explain_unconfirmed, row_from_decision
from buyorwait.forecast import build_forecast
from buyorwait.output_writing import ReviewEntry, write_output, write_review
from buyorwait.plans import decide
from buyorwait.schemas import OutputRow, Request

ERROR_EXPLANATION = ("Not recommended: this request could not be evaluated because of a data problem, "
                     "so it was sent for review instead of guessing.")


@dataclass
class RunResult:
    rows: list[OutputRow]
    review: list[ReviewEntry]
    run_dir: Path
    notes: dict = field(default_factory=dict)


def new_run_dir(label: str = "run") -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = config.RUNS_DIR / f"{stamp}-{label}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def fallback_row(request: Request, explanation: str) -> OutputRow:
    """Spec fallback when no safe payment can be confirmed: not_recommended, nothing paid."""
    return OutputRow(request_id=request.request_id, amount_safe_to_pay="0", affordability_status="not_affordable",
                     recommended_payment_method="not_recommended", payment_plan="none",
                     earliest_date_for_full_payment="", spending_changes_needed="none",
                     decision_explanation=explanation)


def decide_request(ds: Dataset, request: Request, review: list[ReviewEntry]) -> OutputRow:
    profile = ds.profiles.get(request.user_id)
    if profile is None:
        review.append(ReviewEntry(request.request_id, request.user_id, "missing_profile"))
        return fallback_row(request, ERROR_EXPLANATION)
    events = ds.events_by_user.get(request.user_id, [])
    fc, series, unknowns = build_forecast(profile, request, events, ds.rates)
    open_unknowns = [u for u in unknowns if request.request_date <= u.on <= fc.horizon_end]
    if open_unknowns:
        first = open_unknowns[0]
        for u in open_unknowns:
            review.append(ReviewEntry(request.request_id, u.event_id, f"unconfirmed_amount:{u.reason}"))
        return fallback_row(request, explain_unconfirmed(first.description, first.on))
    decision = decide(request, profile, fc, series, ds.options_by_request.get(request.request_id, []))
    return row_from_decision(request, decision, explain(decision, request, profile))


def run(data_dir: Path, output: Path, requests_file: str = "requests.csv", use_model: bool = True,
        only_ids: set[str] | None = None, run_dir: Path | None = None) -> RunResult:
    ds = load_dataset(data_dir, requests_file)
    run_dir = run_dir or new_run_dir()
    review = [ReviewEntry(None, f"{b.file}:{b.line}", f"invalid_input_row:{b.reason}") for b in ds.bad_rows]
    requests = [r for r in ds.requests if only_ids is None or r.request_id in only_ids]
    rows: list[OutputRow] = []
    for request in requests:
        try:
            rows.append(decide_request(ds, request, review))
        except Exception as error:  # one bad row must never break the run
            review.append(ReviewEntry(request.request_id, None, f"error:{type(error).__name__}:{error}"))
            rows.append(fallback_row(request, ERROR_EXPLANATION))
    requested: dict[str, Decimal] = {r.request_id: r.requested_amount for r in requests}
    write_output(rows, output, requested)
    write_review(review, run_dir / "review.csv")
    return RunResult(rows, review, run_dir, {"use_model": use_model})
