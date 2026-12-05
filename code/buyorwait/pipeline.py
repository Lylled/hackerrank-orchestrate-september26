"""Per-request orchestration: load -> forecast -> decide -> explain -> validate -> write.
One bad request never breaks the run: it gets a fallback row and a review entry."""
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from buyorwait import config
from buyorwait.data_loading import BadRow, Dataset, load_dataset
from buyorwait.evidence_application import Fact
from buyorwait.evidence_extraction import candidate_events, extract_image, extract_message
from buyorwait.explanations import explain, explain_unconfirmed, row_from_decision
from buyorwait.forecast import build_forecast
from buyorwait.llm_client import LlmClient
from buyorwait.output_writing import ReviewEntry, write_output, write_review
from buyorwait.plans import decide
from buyorwait.safety_gate import check_text
from buyorwait.schemas import ImageRef, Message, OutputRow, Request

ERROR_EXPLANATION = ("Not recommended: this request could not be evaluated because of a data problem, "
                     "so it was sent for review instead of guessing.")
INVALID_REQUEST_EXPLANATION = ("Not recommended: this request row could not be read, so it was sent for review "
                               "instead of guessing.")
INVALID_OPTION_EXPLANATION = ("Not recommended: a payment option for this request could not be read, so it was "
                              "sent for review instead of guessing.")
INVALID_RECORD_EXPLANATION = ("Not recommended: a financial record or evidence item for this user could not be "
                              "read, so the request was sent for review instead of guessing.")
USER_SCOPED_FILES = {"financial_events.csv", "messages.csv", "images.csv"}


@dataclass
class RunResult:
    rows: list[OutputRow]
    review: list[ReviewEntry]
    run_dir: Path


def new_run_dir(label: str = "run") -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = config.RUNS_DIR / f"{stamp}-{label}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def fallback_row(request_id: str, explanation: str) -> OutputRow:
    """Spec fallback when no safe payment can be confirmed: not_recommended, nothing paid."""
    return OutputRow(request_id=request_id, amount_safe_to_pay="0", affordability_status="not_affordable",
                     recommended_payment_method="not_recommended", payment_plan="none",
                     earliest_date_for_full_payment="", spending_changes_needed="none",
                     decision_explanation=explanation)


Evidence = Message | ImageRef


def evidence_for(ds: Dataset, request: Request) -> list[Evidence]:
    """The user's messages and images that are general or about this request; messages sent after
    request_date were not available yet."""
    messages = [m for m in ds.messages_by_user.get(request.user_id, [])
                if m.request_id in (None, request.request_id) and m.sent_at.date() <= request.request_date]
    images = [i for i in ds.images_by_user.get(request.user_id, []) if i.request_id in (None, request.request_id)]
    return [*messages, *images]


def _evidence_id(item: Evidence) -> str:
    return item.message_id if isinstance(item, Message) else item.image_id


def _category_context(ds: Dataset, user_id: str) -> list[str]:
    """Category names only (stable per user, so cached extractions are reused across requests)."""
    pairs = {(e.category, e.direction) for e in ds.events_by_user.get(user_id, []) if e.direction != "non_cash"}
    return [f"{category} ({'income' if direction == 'credit' else 'expense'})" for category, direction in sorted(pairs)]


def extract_all(ds: Dataset, requests: list[Request], client: LlmClient) -> dict[str, object]:
    """Model extraction for every evidence item the requests need, run concurrently. None = unusable."""
    wanted = {_evidence_id(item): item for r in requests for item in evidence_for(ds, r)}

    def extract(item: Evidence):
        events = ds.events_by_id(item.user_id)
        try:
            if isinstance(item, Message):
                return extract_message(item, candidate_events(item, events), client,
                                       _category_context(ds, item.user_id))
            return extract_image(item, events.get(item.related_event_id or ""), client,
                                 ds.data_dir / "media" / "images")
        except Exception:  # one unreadable item must not stop the run; it is reported as unusable
            return None

    with ThreadPoolExecutor(max_workers=config.EXTRACTION_WORKERS) as pool:
        results = list(pool.map(extract, wanted.values()))
    return dict(zip(wanted, results))


def _unusable_reason(item: Evidence) -> str:
    if isinstance(item, Message):
        gate = check_text(item.message_text)
        return f"evidence_blocked:{gate.reason}" if not gate.allowed else "evidence_no_valid_extraction"
    return "image_unreadable_or_missing"


def decide_request(ds: Dataset, request: Request, review: list[ReviewEntry],
                   extracted: dict[str, object] | None = None) -> OutputRow:
    profile = ds.profiles.get(request.user_id)
    if profile is None:
        review.append(ReviewEntry(request.request_id, request.user_id, "missing_profile"))
        return fallback_row(request.request_id, ERROR_EXPLANATION)
    events = ds.events_by_user.get(request.user_id, [])
    facts: list[Fact] = []
    if extracted is not None:
        for item in evidence_for(ds, request):
            fact = extracted.get(_evidence_id(item))
            if fact is None:
                review.append(ReviewEntry(request.request_id, _evidence_id(item), _unusable_reason(item)))
            else:
                facts.append((item, fact))
    fc, series, unknowns, notes = build_forecast(profile, request, events, ds.rates, facts)
    review.extend(ReviewEntry(request.request_id, note.split(":", 1)[0], note) for note in notes)
    in_window = [u for u in unknowns if request.request_date <= u.on <= fc.horizon_end]
    # A credit whose amount is unknown is simply not counted (spec: no unsupported income);
    # only an unknown debit makes the forecast unsafe to rely on.
    for u in in_window:
        if u.direction == "credit":
            review.append(ReviewEntry(request.request_id, u.event_id, f"uncounted_credit_unknown_amount:{u.reason}"))
    open_unknowns = [u for u in in_window if u.direction != "credit"]
    if open_unknowns:
        first = open_unknowns[0]
        for u in open_unknowns:
            review.append(ReviewEntry(request.request_id, u.event_id, f"unconfirmed_amount:{u.reason}"))
        event = ds.events_by_id(request.user_id).get(first.event_id)
        # a pending debit is reserved today but cites its own date; a projected occurrence cites its own date
        due = event.cash_date if event and not first.projected else first.on
        return fallback_row(request.request_id, explain_unconfirmed(first.description, due))
    decision = decide(request, profile, fc, series, ds.options_by_request.get(request.request_id, []))
    return row_from_decision(request, decision, explain(decision, request, profile))


def _tainting_row(ds: Dataset, request: Request) -> tuple[BadRow, str] | None:
    """The first invalid row that the request depends on, with the explanation to give (strict
    fallback: a row that could not be read is never silently dropped)."""
    for bad in ds.bad_rows:
        if bad.file == "request_payment_options.csv" and bad.request_id == request.request_id:
            return bad, INVALID_OPTION_EXPLANATION
        if (bad.file in USER_SCOPED_FILES and bad.user_id == request.user_id
                and bad.request_id in ("", request.request_id)):
            return bad, INVALID_RECORD_EXPLANATION
    return None


def run(data_dir: Path, output: Path, requests_file: str = "requests.csv", use_model: bool = True,
        only_ids: set[str] | None = None, run_dir: Path | None = None) -> RunResult:
    if use_model and not os.environ.get(config.API_KEY_ENV):
        # Fail loudly: without the key every message and image would silently be dropped.
        raise RuntimeError(f"{config.API_KEY_ENV} is not set; set it or run with --no-model")
    if use_model:
        try:  # the same silent failure as a missing key: every extraction would fail and be dropped
            import anthropic  # noqa: F401
        except ImportError as error:
            raise RuntimeError("the anthropic package is not installed; run pip install -r requirements.txt "
                               "or run with --no-model") from error
    ds = load_dataset(data_dir, requests_file)
    run_dir = run_dir or new_run_dir()
    review = [ReviewEntry(None, f"{b.file}:{b.line}", f"invalid_input_row:{b.reason}") for b in ds.bad_rows]
    requests = [r for r in ds.requests if only_ids is None or r.request_id in only_ids]
    tainted = {r.request_id: t for r in requests if (t := _tainting_row(ds, r))}
    extracted = None
    if use_model:
        client = LlmClient(config.CACHE_DIR, run_dir / "llm_calls.jsonl")
        extracted = extract_all(ds, [r for r in requests if r.request_id not in tainted], client)
    rows: list[OutputRow] = []
    for request in requests:
        if request.request_id in tainted:
            bad, explanation = tainted[request.request_id]
            review.append(ReviewEntry(request.request_id, f"{bad.file}:{bad.line}",
                                      f"invalid_input_row:{bad.file}:{bad.line}"))
            rows.append(fallback_row(request.request_id, explanation))
            continue
        try:
            rows.append(decide_request(ds, request, review, extracted))
        except Exception as error:  # one bad row must never break the run
            review.append(ReviewEntry(request.request_id, None, f"error:{type(error).__name__}:{error}"))
            rows.append(fallback_row(request.request_id, ERROR_EXPLANATION))
    requested: dict[str, Decimal] = {r.request_id: r.requested_amount for r in requests}
    # An invalid request row still gets one output row (appended in line order), never a silent drop.
    for bad in ds.bad_rows:
        if bad.file == requests_file and bad.request_id and (only_ids is None or bad.request_id in only_ids):
            review.append(ReviewEntry(bad.request_id, f"{bad.file}:{bad.line}", f"invalid_input_row:{bad.file}:{bad.line}"))
            rows.append(fallback_row(bad.request_id, INVALID_REQUEST_EXPLANATION))
            requested[bad.request_id] = Decimal(0)
    write_output(rows, output, requested)
    write_review(review, run_dir / "review.csv")
    return RunResult(rows, review, run_dir)
