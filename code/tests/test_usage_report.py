import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "evaluation" / "usage_report.py"
_spec = importlib.util.spec_from_file_location("usage_report", _PATH)
usage_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usage_report)


def test_unpriced_fallback_model_is_reported_without_a_cost():
    """A refusal fallback may answer with a model that has no price in the table: the report still
    lists its calls and tokens, and says the cost is unknown instead of crashing."""
    calls = [{"model": "claude-opus-5-5", "input_tokens": 1000, "output_tokens": 100},
             {"model": "fallback-model", "input_tokens": 500, "output_tokens": 50}]
    summary = usage_report.summarize(calls, requests=2)
    assert summary["per_model"]["fallback-model"]["cost"] is None
    assert summary["total"]["cost"] is None
    text = usage_report.render(summary, Path("runs/x-run"))
    assert "`fallback-model` | 1 |" in text
    assert "unknown (no price for `fallback-model`)" in text
