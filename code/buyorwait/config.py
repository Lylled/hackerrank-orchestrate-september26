"""Constants used by the agent. Each value states why it has that value."""
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = REPO_ROOT / "dataset"  # AGENTS.md 6.4: read the provided files from dataset/
DEFAULT_OUTPUT = REPO_ROOT / "output.csv"  # submission file name required by the spec
CACHE_DIR = REPO_ROOT / ".cache" / "llm"  # generated files kept apart from source
RUNS_DIR = REPO_ROOT / "runs"  # per-run call log, review file and eval reports

FORECAST_DAYS = 90  # spec: "Forecast the user's balance for the next 90 days"

# OD-2 recurrence parameters (general cadences, not tuned to samples)
# Fixed-gap cadences: any steady gap from weekly up to just under a month (weekly, 10-day,
# fortnightly, 3-weekly ...). Monthly bills (gaps of 28-31 days) use the day-of-month rule instead.
FIXED_GAP_MIN_DAYS = 7
FIXED_GAP_MAX_DAYS = 27
FIXED_GAP_TOLERANCE_DAYS = 2  # weekends and short delays
MONTHLY_TOLERANCE_DAYS = 3  # month-length drift
MONTH_DAYS = 30  # length of one monthly cadence for the activity check
MIN_OCCURRENCES_EXPENSE = 3  # two gaps are needed to call a pattern regular
MIN_OCCURRENCES_SALARY = 2  # salary: one gap plus the employer source; still history-supported
ACTIVE_WITHIN_CADENCES = 1.5  # a series that skipped more than one cycle is treated as ended
RECENT_WINDOW_DAYS = 90  # C1/B1 "recent": the same length as the forecast window
# B1: pay whose recent amounts differ by more than a quarter (gig payouts, commission) is variable,
# not dependable salary; normal overtime or tax changes stay inside the band. Needs 3 amounts,
# so a prorated first salary next to a full one is not called variable.
INCOME_STABILITY_RATIO = Decimal("1.25")
INCOME_STABILITY_MIN_AMOUNTS = 3

MAX_SPENDING_CHANGES = 3  # spec: up to three changes

# LLM settings
MODEL = "claude-opus-5-5"  # DECISIONS.md: provider and model decision
API_KEY_ENV = "BUYORWAIT_ANTHROPIC_API_KEY"  # secrets come from the environment only
MAX_OUTPUT_TOKENS = 1024  # extraction records are small JSON objects
API_RETRIES = 3  # transient API errors
API_TIMEOUT_SECONDS = 60
SCHEMA_RETRIES = 2  # guidelines: retry invalid output at most twice with the error
MAX_EVIDENCE_CHARS = 4000  # T6: longer free text is not sent to the model
EFFORT = "medium"  # Opus 5.5 default effort, set explicitly; extraction is short and structured
EXTRACTION_WORKERS = 8  # concurrent model calls during evidence extraction
