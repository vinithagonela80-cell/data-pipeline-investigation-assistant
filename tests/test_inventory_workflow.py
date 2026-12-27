"""End-to-end acceptance cases for synthetic inventory checkpoint files."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from pipeline_investigation import history
from pipeline_investigation.ingestion import CsvLimits


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIRECTORY = ROOT / "sample_data" / "inventory_reconciliation"
INVENTORY = (
    ("Received", "01_received.csv"),
    ("Allocated", "02_allocated.csv"),
    ("Reconciled", "03_reconciled.csv"),
    ("Published", "04_published.csv"),
)


@pytest.fixture
def inventory_case(tmp_path, monkeypatch):
    path = tmp_path / "history.sqlite3"
    monkeypatch.setattr(history, "default_db_path", lambda: path)
    store = history.HistoryStore(path)
    store.initialize()
    return store, store.create_case("Synthetic inventory acceptance")


def start():
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=25).run()
    assert not app.exception
    return app


def test_inventory_reconciliation_exposes_transient_differences(inventory_case):
    store, case_id = inventory_case
    app = start()
    app.number_input(key="ui_count").set_value(4).run()
    # Upload in a different slot order to verify that assigned positions govern comparison.
    for slot, index in enumerate((2, 0, 3, 1)):
        name, filename = INVENTORY[index]
        app.text_input(key=f"ui_name_{slot}").set_value(name)
        app.number_input(key=f"ui_position_{slot}").set_value(index + 1)
        app.file_uploader[slot].set_value((filename, (SAMPLE_DIRECTORY / filename).read_bytes(), "text/csv"))
    app.run()
    next(widget for widget in app.multiselect if widget.label == "Default business key").set_value(
        ["warehouse", "sku"]
    ).run()
    app.button(key="ui_submit").click().run()
    assert not app.exception
    result = app.session_state["ui_result"]
    assert [item.name for item in result.checkpoints] == [name for name, _ in INVENTORY]
    assert [item.row_count for item in result.checkpoints] == [4, 4, 4, 4]
    assert result.first_structural_divergence is None
    assert result.first_record_divergence.transition_number == 1
    assert result.unresolved_record_transitions == ()

    # Independent hand-counted results in missing, additional, changed, unchanged order.
    pairs = [item.comparison for item in (*result.transitions, result.source_to_final)]
    assert [(pair.counts.missing, pair.counts.additional, pair.counts.changed, pair.counts.unchanged)
            for pair in pairs] == [(1, 1, 1, 2), (0, 0, 2, 2), (1, 1, 1, 2), (0, 0, 0, 4)]
    assert {(finding.kind, finding.key, finding.columns, finding.before, finding.after)
            for finding in pairs[1].findings} == {
        ("changed", ("North", "0007"), ("on_hand", "on_hand"), "12", "10"),
        ("changed", ("West", "0100"), ("state", "state"), "ready", ""),
    }
    assert any("First observed record-level divergence at transition 1" in item.value for item in app.text)
    saved, = store.list_runs(case_id)
    assert saved.status == "completed"


@pytest.mark.parametrize("bad_input", ["empty", "oversized"])
def test_invalid_upload_only_saves_a_blocked_attempt_on_request(inventory_case, bad_input):
    store, case_id = inventory_case
    app = start()
    payload = b"" if bad_input == "empty" else b"x" * (CsvLimits().max_bytes + 1)
    expected = "requires a header" if bad_input == "empty" else "at most 5 MiB"
    app.file_uploader[0].set_value(("source.csv", b"id,value\n0001,ready\n", "text/csv"))
    app.file_uploader[1].set_value(("invalid.csv", payload, "text/csv"))
    app.run()
    assert not app.exception
    assert any(expected in item.value for item in app.text)
    assert "ui_result" not in app.session_state
    assert not store.list_runs(case_id)
    app.button(key="ui_record_blocked").click().run()
    assert not app.exception
    saved, = store.list_runs(case_id)
    snapshot = store.get_run(case_id, saved.id)
    assert saved.status == "blocked"
    assert expected in snapshot.result["validation_issue"]
    assert snapshot.result["transitions"] == []
