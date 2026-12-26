from contextlib import closing
from datetime import UTC, datetime
from io import BytesIO
import sqlite3

import pytest

from pipeline_investigation.history import HistoryError, HistoryStore, MAX_SAVED_FINDINGS
from pipeline_investigation.investigation import CheckpointInput, ComparisonSettings, investigate


@pytest.fixture
def store(tmp_path):
    store = HistoryStore(tmp_path / "nested" / "history.sqlite3")
    store.initialize()
    return store


def compare(before=b"id,v\n1,A\n", after=b"id,v\n1,B\n", *, confirm=False):
    return investigate(
        (CheckpointInput("Source", BytesIO(before)), CheckpointInput("Final", BytesIO(after))),
        key_columns=("id",),
        transition_settings={
            ("Source", "Final"): ComparisonSettings(("id",), confirm_schema=confirm),
        },
    )


def test_initialize_and_reopen_linked_cases_and_runs(store):
    start = datetime.now(UTC)
    first_case = store.create_case("Warehouse reconciliation")
    second_case = store.create_case("Pipeline follow-up")
    first_id = store.save_run(first_case, compare())
    second_id = store.save_run(first_case, compare(after=b"id,v\n1,A\n"))
    reopened = HistoryStore(store.path)
    reopened.initialize()
    assert {case.id for case in reopened.list_cases()} == {first_case, second_case}
    assert [run.id for run in reopened.list_runs(first_case)] == [second_id, first_id]
    assert reopened.list_runs(second_case) == []
    first, second = (reopened.get_run(first_case, run_id) for run_id in (first_id, second_id))
    assert first.result["transitions"][0]["counts"]["changed"] == 1
    assert second.result["transitions"][0]["counts"]["unchanged"] == 1
    assert first.result_version == second.result_version == 1
    for item in (first, second, *reopened.list_activity(first_case)):
        timestamp = datetime.fromisoformat(item.created_at)
        assert timestamp.tzinfo is not None and timestamp.utcoffset().total_seconds() == 0
        assert start <= timestamp <= datetime.now(UTC)
    with pytest.raises(HistoryError, match="selected case"):
        reopened.get_run(second_case, first_id)


def test_pending_and_approved_attempts_remain_separate(store):
    case = store.create_case("Schema review")
    later = b"id,v,other\n1,B,C\n"
    pending = store.save_run(case, compare(after=later))
    approved = store.save_run(case, compare(after=later, confirm=True), approved_pair=(1, 2))
    pending_run = store.get_run(case, pending)
    assert pending_run.status == "awaiting_confirmation"
    assert pending_run.result["transitions"][0]["counts"] is None
    approved_run = store.get_run(case, approved)
    assert approved_run.status == "incomplete"
    assert approved_run.result["transitions"][0]["settings"]["confirm_schema"] is True
    assert approved_run.result["transitions"][0]["counts"]["changed"] == 1
    decisions = [event for event in store.list_activity(case) if event.kind == "schema_approved"]
    assert len(decisions) == 1 and decisions[0].run_id == approved
    assert decisions[0].detail == {"before_position": 1, "after_position": 2}


def test_blocked_runs_keep_validation_without_duplicate_key_values(store):
    case = store.create_case("Blocked cases")
    blocked = store.save_run(case, compare(
        before=b"id,v\nINERT_PRIVATE_KEY,A\nINERT_PRIVATE_KEY,B\n,C\n",
    ))
    run = store.get_run(case, blocked)
    assert run.status == "blocked"
    pair = run.result["transitions"][0]
    assert pair["counts"] is None
    assert pair["before_keys"]["duplicate_key_count"] == 1
    assert pair["before_keys"]["duplicate_row_count"] == 2
    assert pair["before_keys"]["blank_row_count"] == 1
    assert "duplicate_key_examples" not in pair["before_keys"]
    assert b"INERT_PRIVATE_KEY" not in store.path.read_bytes()
    rejected = store.save_blocked_input(case, "Checkpoint 2: malformed CSV", [(1, "Source", 12)])
    assert store.get_run(case, rejected).result["validation_issue"] == "Checkpoint 2: malformed CSV"


def test_storage_retains_mappings_and_caps_evidence_without_raw_rows(store):
    case = store.create_case("Masked evidence")
    before = "".join(f"RAWKEY{i},RAW_BEFORE{i}\n" for i in range(120))
    after = "".join(f"RAWKEY{i},RAW_AFTER{i}\n" for i in range(120))
    result = investigate(
        (
            CheckpointInput(r"C:\Users\example\private.csv", BytesIO(f"id,amount\n{before}".encode())),
            CheckpointInput("Final", BytesIO(f"id,total\n{after}".encode())),
        ),
        key_columns=("id",),
        transition_settings={
            (r"C:\Users\example\private.csv", "Final"): ComparisonSettings(("id",), {"amount": "total"}, True),
        },
    )
    saved = store.get_run(case, store.save_run(case, result))
    snapshot = saved.result
    pair = snapshot["transitions"][0]
    assert snapshot["checkpoints"][0]["name"] == "[redacted]"
    assert pair["settings"]["column_mapping"] == [["amount", "total"]]
    assert pair["counts"]["changed"] == 120
    assert pair["history_omitted_findings"] == 120 - MAX_SAVED_FINDINGS
    assert len(pair["findings"]) == MAX_SAVED_FINDINGS
    assert all(item == {"kind": "changed", "columns": ["amount", "total"]} for item in pair["findings"])
    for marker in (b"RAWKEY", b"RAW_BEFORE", b"RAW_AFTER", b"private.csv"):
        assert marker not in store.path.read_bytes()


def test_case_updates_are_parameterized_and_only_log_changes(store):
    name = "Bob's orders'); DROP TABLE cases; --"
    case = store.create_case(name)
    assert store.update_case(case, "In Progress", "Review Bob's orders", "Correct the source join")
    assert not store.update_case(case, "In Progress", "Review Bob's orders", "Correct the source join")
    assert store.update_case(case, "Resolved", "Reviewed", "Join corrected")
    assert store.update_case(case, "Closed", "Reviewed", "Join corrected")
    assert store.update_case(case, "Open", "Reopened", "password=should-not-be-stored")
    loaded = store.list_cases()[0]
    assert loaded.name == name and loaded.status == "Open"
    assert loaded.resolution_notes == "Reopened"
    assert loaded.corrective_action == "[redacted]"
    assert b"should-not-be-stored" not in store.path.read_bytes()
    events = store.list_activity(case)
    assert sum(event.kind == "status_changed" for event in events) == 4
    assert sum(event.kind == "resolution_changed" for event in events) == 3


def test_transaction_rolls_back_run_and_case_updates_on_activity_failure(store):
    case = store.create_case("Rollback")
    with closing(sqlite3.connect(store.path)) as db, db:
        db.executescript("""
            CREATE TRIGGER reject_activity BEFORE INSERT ON activity_events
            WHEN NEW.kind IN ('run_saved', 'status_changed')
            BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END;
        """)
    with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
        store.save_run(case, compare(), approved_pair=(1, 2))
    with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
        store.update_case(case, "Resolved", "notes", "action")
    assert store.list_runs(case) == []
    assert store.list_cases()[0].status == "Open"
    assert store.list_cases()[0].resolution_notes == ""
    assert [item.kind for item in store.list_activity(case)] == ["case_created"]


def test_foreign_keys_are_enforced_and_delete_does_not_mutate_other_runs(store):
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        store.save_run("missing", compare())
    case = store.create_case("Delete one run")
    keep = store.save_run(case, compare())
    remove = store.save_run(case, compare())
    store.delete_run(case, remove)
    assert [run.id for run in store.list_runs(case)] == [keep]
    events = store.list_activity(case)
    assert [event.kind for event in events] == ["run_deleted", "run_saved", "run_saved", "case_created"]
    assert events[0].detail == {"run_id": remove}
    assert events[1].run_id is None and events[1].detail["deleted_run_id"] == remove


def test_failed_or_wrong_case_deletion_leaves_run_and_events_intact(store):
    owner = store.create_case("Owner case")
    other = store.create_case("Other case")
    run_id = store.save_run(owner, compare())
    before = store.list_activity(owner)
    with pytest.raises(HistoryError, match="selected case"):
        store.delete_run(other, run_id)
    with closing(sqlite3.connect(store.path)) as db, db:
        db.executescript("""
            CREATE TRIGGER reject_delete_activity BEFORE INSERT ON activity_events
            WHEN NEW.kind = 'run_deleted'
            BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END;
        """)
    with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
        store.delete_run(owner, run_id)
    assert store.get_run(owner, run_id).id == run_id
    assert store.list_activity(owner) == before


def test_paths_and_common_credential_forms_are_masked_before_writing(store):
    case = store.create_case("/srv/local/private.csv")
    store.update_case(
        case, "Open", "token=synthetic-value",
        "https://synthetic-user:synthetic-password@example.invalid/endpoint",
    )
    saved = store.list_cases()[0]
    assert (saved.name, saved.resolution_notes, saved.corrective_action) == ("[redacted]",) * 3
    raw = store.path.read_bytes()
    for marker in (b"private.csv", b"synthetic-value", b"synthetic-password"):
        assert marker not in raw
