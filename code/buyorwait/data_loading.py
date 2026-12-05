"""Read the dataset CSV files into validated schema objects."""
import csv
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ValidationError

from buyorwait.schemas import (
    Event,
    ExchangeRate,
    ImageRef,
    Message,
    PaymentOption,
    Profile,
    Request,
)


class DataValidationError(Exception):
    """The dataset breaks a rule that makes the whole run unreliable (e.g. duplicate ids)."""


@dataclass
class BadRow:
    file: str
    line: int
    reason: str
    request_id: str = ""  # raw ids read from the invalid row (empty when the file has no such column)
    user_id: str = ""


@dataclass
class Dataset:
    data_dir: Path
    profiles: dict[str, Profile]
    events_by_user: dict[str, list[Event]]
    requests: list[Request]
    options_by_request: dict[str, list[PaymentOption]]
    messages_by_user: dict[str, list[Message]]
    images_by_user: dict[str, list[ImageRef]]
    rates: list[ExchangeRate]
    bad_rows: list[BadRow] = field(default_factory=list)

    def events_by_id(self, user_id: str) -> dict[str, Event]:
        return {e.event_id: e for e in self.events_by_user.get(user_id, [])}


def _read_rows[M: BaseModel](
    path: Path, model: type[M], id_field: str | None, bad_rows: list[BadRow], reserve_invalid_ids: bool = False
) -> list[M]:
    """Parse every row; invalid rows are collected in bad_rows, duplicate ids abort. With
    reserve_invalid_ids (the requests file), an invalid row's id also counts for the duplicate check,
    because that row still gets an output row of its own."""
    if not path.exists():
        raise DataValidationError(f"missing input file: {path.name}")
    rows: list[M] = []
    seen: set[str] = set()
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [name for name in model.model_fields if name not in (reader.fieldnames or [])]
        required_missing = [n for n in missing if model.model_fields[n].is_required()]
        if required_missing:
            raise DataValidationError(f"{path.name}: missing columns {required_missing}")
        for line_number, raw in enumerate(reader, start=2):
            row_id = (raw.get(id_field) or "").strip() if id_field else None
            if id_field and row_id in seen:
                raise DataValidationError(f"{path.name}: duplicate {id_field} {row_id}")
            try:
                rows.append(model.model_validate({k: v for k, v in raw.items() if k in model.model_fields}))
            except ValidationError as error:
                bad_rows.append(BadRow(path.name, line_number, str(error).splitlines()[0],
                                       (raw.get("request_id") or "").strip(), (raw.get("user_id") or "").strip()))
                if reserve_invalid_ids and row_id:
                    seen.add(row_id)
                continue
            if row_id:
                seen.add(row_id)
    return rows


def _group[M: BaseModel](rows: list[M], key: str) -> dict[str, list[M]]:
    grouped: dict[str, list[M]] = defaultdict(list)
    for row in rows:
        grouped[getattr(row, key)].append(row)
    return dict(grouped)


def load_dataset(data_dir: Path, requests_file: str = "requests.csv") -> Dataset:
    bad: list[BadRow] = []
    profiles = _read_rows(data_dir / "financial_profiles.csv", Profile, "user_id", bad)
    events = _read_rows(data_dir / "financial_events.csv", Event, "event_id", bad)
    requests = _read_rows(data_dir / requests_file, Request, "request_id", bad, reserve_invalid_ids=True)
    options = _read_rows(data_dir / "request_payment_options.csv", PaymentOption, "payment_option_id", bad)
    messages = _read_rows(data_dir / "messages.csv", Message, "message_id", bad)
    images = _read_rows(data_dir / "images.csv", ImageRef, "image_id", bad)
    rates = _read_rows(data_dir / "exchange_rates.csv", ExchangeRate, None, bad)
    return Dataset(
        data_dir=data_dir,
        profiles={p.user_id: p for p in profiles},
        events_by_user=_group(events, "user_id"),
        requests=requests,
        options_by_request=_group(options, "request_id"),
        messages_by_user=_group(messages, "user_id"),
        images_by_user=_group(images, "user_id"),
        rates=rates,
        bad_rows=bad,
    )
