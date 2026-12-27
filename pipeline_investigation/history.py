"""SQLite case history and a bounded, masked representation of investigation runs."""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from .guidance import for_investigation
from .investigation import NO_ADJACENT_RECORD_COMPARISONS, NO_OBSERVED_DIFFERENCES_WITH_GAPS, comparison_outcome
from .models import ComparisonStatus


CASE_STATUSES = ("Open", "In Progress", "Resolved", "Closed")
MAX_SAVED_FINDINGS = 100
RESULT_VERSION = 1

_SCHEMA = """
BEGIN;
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 120),
    status TEXT NOT NULL CHECK(status IN ('Open', 'In Progress', 'Resolved', 'Closed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolution_notes TEXT NOT NULL DEFAULT '' CHECK(length(resolution_notes) <= 2000),
    corrective_action TEXT NOT NULL DEFAULT '' CHECK(length(corrective_action) <= 2000)
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY NOT NULL,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('completed', 'incomplete', 'blocked', 'awaiting_confirmation')),
    result_version INTEGER NOT NULL CHECK(result_version > 0),
    result_json TEXT NOT NULL CHECK(json_valid(result_json)),
    UNIQUE(case_id, id)
);
CREATE TABLE IF NOT EXISTS activity_events (
    id INTEGER PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    run_id TEXT,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('case_created', 'run_saved', 'schema_approved',
        'status_changed', 'resolution_changed', 'run_deleted')),
    detail_json TEXT NOT NULL CHECK(json_valid(detail_json)),
    FOREIGN KEY(case_id, run_id) REFERENCES runs(case_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS runs_by_case ON runs(case_id, created_at);
CREATE INDEX IF NOT EXISTS events_by_case ON activity_events(case_id, id);
PRAGMA user_version = 1;
COMMIT;
"""

# Mask familiar address, path and credential shapes in retained labels or notes.
# This is supplemental to never collecting raw keys, record values or uploaded files.
_SENSITIVE = re.compile(
    r"-----BEGIN [^-\r\n]*PRIVATE KEY-----.*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)"
    r"|\b[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@[^\s'\"]+"
    r"|(?<![\w:/])(?:[A-Za-z]:[\\/]|\\\\|/(?!/))[^\r\n'\"]+"
    r"|\b(?:password|passwd|api[_ -]?key|(?:access[_ -]?)?token|secret)\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|\S+)"
    r"|\b(?:gh[pousr]_[A-Za-z0-9_]{10,}|github_pat_[A-Za-z0-9_]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b"
    r"|\bBearer\s+\S+"
    r"|[\w.%+-]+@[\w.-]+\.[a-z]{2,}",
    re.IGNORECASE | re.DOTALL,
)


class HistoryError(ValueError):
    """A history operation cannot be completed with the supplied input."""


class CaseEditConflict(HistoryError):
    """Case details no longer match the values shown on the submitted form."""


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    name: str
    status: str
    created_at: str
    updated_at: str
    resolution_notes: str
    corrective_action: str


@dataclass(frozen=True, slots=True)
class RunSummary:
    id: str
    case_id: str
    created_at: str
    status: str
    result_version: int


@dataclass(frozen=True, slots=True)
class SavedRun(RunSummary):
    result: dict


@dataclass(frozen=True, slots=True)
class Activity:
    created_at: str
    kind: str
    run_id: str | None
    detail: dict


def default_db_path():
    local = os.environ.get("LOCALAPPDATA")
    data_directory = Path(local) if local else Path.home() / ".local" / "share"
    return data_directory / "Data Pipeline Investigation Assistant" / "history.sqlite3"


def _utc_now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _safe_text(value, limit=256):
    masked = _SENSITIVE.sub("[redacted]", value)
    return masked if len(masked) <= limit else masked[:limit - 1] + "…"


def _labels(values):
    return [_safe_text(value) for value in values]


def _pairs(pairs):
    return [_labels(pair) for pair in pairs]


def _key_summary(keys):
    if keys is None:
        return None
    return {
        "columns": _labels(keys.columns),
        "missing_columns": _labels(keys.missing_columns),
        "blank_row_count": keys.blank_row_count,
        "blank_row_examples": list(keys.blank_row_examples),
        "duplicate_key_count": keys.duplicate_key_count,
        "duplicate_row_count": keys.duplicate_row_count,
    }


def _snapshot_pair(transition):
    pair = transition.comparison
    settings = transition.settings
    retained = pair.findings[:MAX_SAVED_FINDINGS]
    return {
        "before_position": transition.before_position,
        "after_position": transition.after_position,
        "status": pair.status.value,
        "settings": {
            "key_columns": _labels(settings.key_columns),
            "column_mapping": _pairs(settings.column_mapping.items()),
            "confirm_schema": settings.confirm_schema,
        },
        "schema": {
            "added_columns": _labels(pair.added_columns),
            "removed_columns": _labels(pair.removed_columns),
            "unmatched_before": _labels(pair.unmatched_before),
            "unmatched_after": _labels(pair.unmatched_after),
            "comparable_columns": _pairs(pair.comparable_columns),
        },
        "before_keys": _key_summary(pair.before_keys),
        "after_keys": _key_summary(pair.after_keys),
        "counts": asdict(pair.counts) if pair.counts is not None else None,
        "affected_columns": _pairs(pair.affected_columns),
        "issues": _labels(pair.issues),
        "findings": [
            {"kind": item.kind.value, "columns": _labels(item.columns) if item.columns else None}
            for item in retained
        ],
        "engine_omitted_findings": pair.omitted_findings,
        "history_omitted_findings": len(pair.findings) - len(retained),
    }


def _snapshot(result):
    return {
        "checkpoints": [
            {
                "name": _safe_text(item.name), "row_count": item.row_count, "byte_count": item.byte_count,
                "columns": _labels(item.columns),
                "null_counts": [[_safe_text(column), count] for column, count in item.null_counts.items()],
            }
            for item in result.checkpoints
        ],
        "transitions": [_snapshot_pair(item) for item in result.transitions],
        "guidance": [asdict(item) for item in for_investigation(result)],
        "source_to_final": _snapshot_pair(result.source_to_final),
        "transition_status_counts": {key.value: value for key, value in result.transition_status_counts.items()},
        "unresolved_record_transitions": list(result.unresolved_record_transitions),
        "first_structural_divergence": asdict(result.first_structural_divergence) if result.first_structural_divergence else None,
        "first_record_divergence": asdict(result.first_record_divergence) if result.first_record_divergence else None,
        "record_summary": _safe_text(result.record_summary, 1024),
        "input_bytes": result.input_bytes,
        "input_cells": result.input_cells,
    }


def saved_record_summary(result):
    """Present the available adjacent evidence without rewriting saved snapshots."""
    adjacent = result["transitions"]
    if adjacent and result["first_record_divergence"] is None and all("counts" in pair for pair in adjacent):
        if all(pair["counts"] is None for pair in adjacent):
            return NO_ADJACENT_RECORD_COMPARISONS
        if result["unresolved_record_transitions"]:
            return NO_OBSERVED_DIFFERENCES_WITH_GAPS
    return result["record_summary"]


def _saved_outcome(recorded, adjacent, endpoint):
    if not adjacent or endpoint is None:
        return recorded
    try:
        statuses = tuple(ComparisonStatus(value) for value in (*adjacent, endpoint))
    except ValueError:
        return recorded
    return comparison_outcome(statuses).value


class HistoryStore:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                db.executescript(_SCHEMA)
            elif version != 1:
                raise HistoryError("The local history database uses an unsupported schema version.")

    @staticmethod
    def _event(db, case_id, now, kind, detail, run_id=None):
        db.execute(
            "INSERT INTO activity_events(case_id, run_id, created_at, kind, detail_json) VALUES (?, ?, ?, ?, ?)",
            (case_id, run_id, now, kind, json.dumps(detail)),
        )

    def create_case(self, name):
        name = _safe_text(name.strip(), 120)
        if not name:
            raise HistoryError("Enter a case name.")
        case_id, now = uuid4().hex, _utc_now()
        with self._connect() as db:
            db.execute(
                "INSERT INTO cases(id, name, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (case_id, name, "Open", now, now),
            )
            self._event(db, case_id, now, "case_created", {})
        return case_id

    def list_cases(self):
        with self._connect() as db:
            return [Case(**row) for row in db.execute("SELECT * FROM cases ORDER BY updated_at DESC, rowid DESC")]

    def get_case(self, case_id):
        with self._connect() as db:
            row = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if row is None:
            raise HistoryError("This case no longer exists.")
        return Case(**row)

    def update_case(self, case_id, status, resolution_notes, corrective_action, *, expected_case: Case | None = None):
        if status not in CASE_STATUSES:
            raise HistoryError("Choose a supported case status.")
        resolution_notes = _safe_text(resolution_notes, 2000)
        corrective_action = _safe_text(corrective_action, 2000)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
            if current is None:
                raise HistoryError("This case no longer exists.")
            if expected_case is not None and (
                expected_case.id != case_id or any(
                    current[field] != getattr(expected_case, field)
                    for field in ("status", "resolution_notes", "corrective_action")
                )
            ):
                raise CaseEditConflict("Case details changed since this form was opened.")
            changed = [
                name for name, value in (("resolution_notes", resolution_notes), ("corrective_action", corrective_action))
                if current[name] != value
            ]
            if current["status"] == status and not changed:
                return False
            now = _utc_now()
            db.execute(
                "UPDATE cases SET status = ?, resolution_notes = ?, corrective_action = ?, updated_at = ? WHERE id = ?",
                (status, resolution_notes, corrective_action, now, case_id),
            )
            if current["status"] != status:
                self._event(db, case_id, now, "status_changed", {"from": current["status"], "to": status})
            if changed:
                self._event(db, case_id, now, "resolution_changed", {"fields": changed})
        return True

    def save_run(self, case_id, result, *, approved_pair=None):
        return self._insert_run(case_id, result.outcome.value, _snapshot(result), approved_pair)

    def save_blocked_input(self, case_id, issue, checkpoints=()):
        return self._insert_run(case_id, "blocked", {
            "validation_issue": _safe_text(issue, 1024),
            "checkpoints": [
                {"position": position, "name": _safe_text(name), "byte_count": size}
                for position, name, size in checkpoints
            ],
            "transitions": [],
            "source_to_final": None,
        })

    def _insert_run(self, case_id, outcome, snapshot, approved_pair=None):
        run_id, now = uuid4().hex, _utc_now()
        with self._connect() as db:
            db.execute(
                "INSERT INTO runs(id, case_id, created_at, status, result_version, result_json) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, case_id, now, outcome, RESULT_VERSION, json.dumps(snapshot)),
            )
            if approved_pair is not None:
                self._event(db, case_id, now, "schema_approved", {
                    "before_position": approved_pair[0], "after_position": approved_pair[1],
                }, run_id)
            self._event(db, case_id, now, "run_saved", {"status": outcome}, run_id)
            db.execute("UPDATE cases SET updated_at = ? WHERE id = ?", (now, case_id))
        return run_id

    def list_runs(self, case_id):
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, case_id, created_at, status, result_version, "
                "CASE WHEN status IN ('blocked', 'awaiting_confirmation') AND result_version = ? "
                "THEN (SELECT json_group_array(json_extract(value, '$.status')) "
                "FROM json_each(result_json, '$.transitions')) END AS adjacent, "
                "CASE WHEN status IN ('blocked', 'awaiting_confirmation') AND result_version = ? "
                "THEN json_extract(result_json, '$.source_to_final.status') END AS endpoint "
                "FROM runs WHERE case_id = ? "
                "ORDER BY created_at DESC, rowid DESC",
                (RESULT_VERSION, RESULT_VERSION, case_id),
            )
            summaries = []
            for row in rows:
                values = dict(row)
                adjacent_json = values.pop("adjacent")
                endpoint = values.pop("endpoint")
                if adjacent_json:
                    values["status"] = _saved_outcome(values["status"], json.loads(adjacent_json), endpoint)
                summaries.append(RunSummary(**values))
            return summaries

    def run_exists(self, case_id, run_id):
        with self._connect() as db:
            return db.execute(
                "SELECT 1 FROM runs WHERE case_id = ? AND id = ?", (case_id, run_id)
            ).fetchone() is not None

    def get_run(self, case_id, run_id):
        with self._connect() as db:
            row = db.execute("SELECT * FROM runs WHERE case_id = ? AND id = ?", (case_id, run_id)).fetchone()
        if row is None:
            raise HistoryError("This run no longer exists in the selected case.")
        values = dict(row)
        if values["result_version"] != RESULT_VERSION:
            raise HistoryError("This run uses an unsupported result version.")
        result = json.loads(values.pop("result_json"))
        if values["status"] in ("blocked", "awaiting_confirmation"):
            values["status"] = _saved_outcome(
                values["status"], [pair.get("status") for pair in result["transitions"]],
                (result["source_to_final"] or {}).get("status"),
            )
        return SavedRun(**values, result=result)

    def list_activity(self, case_id):
        with self._connect() as db:
            rows = db.execute(
                "SELECT created_at, kind, run_id, detail_json FROM activity_events WHERE case_id = ? ORDER BY id DESC",
                (case_id,),
            )
            return [Activity(row["created_at"], row["kind"], row["run_id"], json.loads(row["detail_json"])) for row in rows]

    def delete_run(self, case_id, run_id):
        with self._connect() as db:
            # Retain minimal activity evidence without a foreign key to the deleted payload.
            db.execute(
                "UPDATE activity_events SET run_id = NULL, "
                "detail_json = json_set(detail_json, '$.deleted_run_id', ?) "
                "WHERE case_id = ? AND run_id = ?",
                (run_id, case_id, run_id),
            )
            removed = db.execute("DELETE FROM runs WHERE case_id = ? AND id = ?", (case_id, run_id))
            if removed.rowcount != 1:
                raise HistoryError("This run no longer exists in the selected case.")
            now = _utc_now()
            self._event(db, case_id, now, "run_deleted", {"run_id": run_id})
            db.execute("UPDATE cases SET updated_at = ? WHERE id = ?", (now, case_id))
