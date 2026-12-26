from pathlib import Path
import sqlite3

import pytest

from streamlit.testing.v1 import AppTest

from pipeline_investigation import history
from pipeline_investigation.models import ComparisonStatus, RecordCounts


APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture(autouse=True)
def test_store(tmp_path, monkeypatch):
    path = tmp_path / "history.sqlite3"
    monkeypatch.setattr(history, "default_db_path", lambda: path)
    store = history.HistoryStore(path)
    store.initialize()
    store.create_case("Synthetic test case")
    return store


def start():
    app = AppTest.from_file(str(APP), default_timeout=25).run()
    assert not app.exception
    return app


def upload(app, csvs):
    for widget, data in zip(app.file_uploader, csvs, strict=True):
        widget.set_value(("orders.csv", data, "text/csv"))
    app.run()
    assert not app.exception


def choose_key(app):
    next(widget for widget in app.multiselect if widget.label == "Default business key").set_value(["id"]).run()
    assert not app.exception


def result_is_hidden(app):
    assert "ui_result" not in app.session_state
    assert not any(section.value == "3. Investigation results" for section in app.header)


def test_demo_run_and_reset():
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    app.button(key="ui_submit").click().run()
    assert not app.exception
    result = app.session_state["ui_result"]
    assert result.first_record_divergence.transition_number == 2
    assert result.transitions[1].comparison.counts == RecordCounts(1, 1, 5, 2, 3)
    assert result.source_to_final.comparison.counts == RecordCounts(1, 1, 5, 2, 3)
    assert any(metric.label == "Changed" and metric.value == "2" for metric in app.metric)
    app.button(key="reset").click().run()
    assert not app.exception
    assert app.radio(key="ui_mode").value == "Upload CSVs"
    result_is_hidden(app)


def test_invalid_csv_is_reported():
    app = start()
    upload(app, [b"id,v\n1,A\n", b"id,v\n1\n"])
    assert app.error[0].value == "Check the checkpoint inputs."
    assert any("header has 2" in item.value for item in app.text)
    result_is_hidden(app)


def test_duplicate_keys_block_and_display_diagnostics():
    app = start()
    upload(app, [b"id,v\n1,A\n1,B\n", b"id,v\n1,A\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    assert not app.exception
    assert app.session_state["ui_result"].transitions[0].comparison.status == ComparisonStatus.BLOCKED
    assert any("duplicate keys" in item.value for item in app.text)


def test_schema_confirmation_is_explicit_and_file_replacement_invalidates_it():
    app = start()
    upload(app, [b"id,v\n1,A\n", b"id,v,extra\n1,B,X\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    assert not app.exception
    pair = app.session_state["ui_result"].transitions[0].comparison
    assert pair.status == ComparisonStatus.AWAITING_CONFIRMATION and pair.counts is None
    assert any('Added columns: "extra"' in item.value for item in app.text)
    next(button for button in app.button if button.label == "Approve this comparison").click().run()
    assert not app.exception
    assert app.session_state["ui_result"].transitions[0].comparison.counts.changed == 1
    app.file_uploader[1].set_value(("orders.csv", b"id,v,extra\n1,C,X\n", "text/csv")).run()
    assert not app.exception
    result_is_hidden(app)
    choose_key(app)
    app.button(key="ui_submit").click().run()
    assert app.session_state["ui_result"].transitions[0].comparison.status == ComparisonStatus.AWAITING_CONFIRMATION


def test_mapping_changes_invalidate_approval_and_show_mapped_fields():
    app = start()
    upload(app, [b"id,amount\n1,10\n", b"id,total\n1,11\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    next(button for button in app.button if button.label == "Approve this comparison").click().run()
    assert app.session_state["ui_result"].transitions[0].comparison.status == ComparisonStatus.PRESENCE_ONLY
    app.checkbox[0].check().run()
    app.selectbox[1].set_value("total").run()
    assert not app.exception
    result_is_hidden(app)
    app.button(key="ui_submit").click().run()
    pair = app.session_state["ui_result"].transitions[0].comparison
    assert pair.status == ComparisonStatus.AWAITING_CONFIRMATION
    assert pair.comparable_columns == (("amount", "total"),)
    next(button for button in app.button if button.label == "Approve this comparison").click().run()
    assert not app.exception
    pair = app.session_state["ui_result"].transitions[0].comparison
    assert pair.counts.changed == 1
    assert pair.findings[0].columns == ("amount", "total")


def test_order_and_key_changes_invalidate_results():
    app = start()
    upload(app, [b"id,other,v\n1,10,A\n", b"id,other,v\n1,10,B\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    next(widget for widget in app.multiselect if widget.label == "Default business key").set_value(["other"]).run()
    assert not app.exception
    result_is_hidden(app)
    app.button(key="ui_submit").click().run()
    assert app.session_state["ui_result"].transitions[0].comparison.counts.changed == 1
    app.number_input(key="ui_position_0").set_value(2)
    app.number_input(key="ui_position_1").set_value(1)
    app.run()
    assert not app.exception
    result_is_hidden(app)
    assert app.session_state["ui_previews"][0].name == "Checkpoint 2"


def test_reset_clears_uploaded_files_and_results():
    app = start()
    upload(app, [b"id,v\n1,A\n", b"id,v\n1,B\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    app.button(key="reset").click().run()
    assert not app.exception
    assert all(widget.value is None for widget in app.file_uploader)
    result_is_hidden(app)


def test_same_content_replacement_still_requires_approval():
    app = start()
    later = b"id,v,extra\n0007,B,X\n"
    upload(app, [b"id,v\n0007,A\n", later])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    next(button for button in app.button if button.label == "Approve this comparison").click().run()
    assert app.session_state["ui_approvals"] == {(1, 2)}
    app.file_uploader[1].set_value(("replacement.csv", later, "text/csv")).run()
    assert not app.exception
    result_is_hidden(app)
    choose_key(app)
    app.button(key="ui_submit").click().run()
    assert app.session_state["ui_result"].transitions[0].comparison.status == ComparisonStatus.AWAITING_CONFIRMATION


def test_missing_composite_component_does_not_shorten_default_key():
    app = start()
    app.number_input(key="ui_count").set_value(3).run()
    upload(app, [b"id,line,v\n01,2,A\n", b"id,v\n01,B\n", b"id,v\n01,C\n"])
    next(widget for widget in app.multiselect if widget.label == "Default business key").set_value(["id", "line"]).run()
    app.button(key="ui_submit").click().run()
    assert not app.exception
    transition = app.session_state["ui_result"].transitions[1]
    assert transition.settings.key_columns == ("id", "line")
    assert transition.comparison.status == ComparisonStatus.BLOCKED
    assert any('Default key fields missing here: "line"' in item.value for item in app.text)


def test_result_table_distinguishes_empty_literal_and_not_applicable():
    app = start()
    upload(app, [
        b"id,line,v\n0007, 2 ,\n0008, 2 ,x\n",
        b"id,line,v\n0007, 2 ,Empty value\n",
    ])
    next(widget for widget in app.multiselect if widget.label == "Default business key").set_value(["id", "line"]).run()
    app.button(key="ui_submit").click().run()
    assert not app.exception
    findings = next(table.value for table in app.dataframe if "Finding" in table.value.columns)
    assert findings['Key 1: "id"'].tolist() == ['"0008"', '"0007"']
    assert findings['Key 2: "line"'].tolist() == ['" 2 "', '" 2 "']
    assert findings["Before"].tolist() == ["Not applicable", "Empty value"]
    assert findings["After"].tolist() == ["Not applicable", '"Empty value"']
    fields = next(table.value for table in app.dataframe if list(table.value.columns) == ["Earlier column", "Later column"])
    assert fields.iloc[0].tolist() == ['"v"', '"v"']


def test_duplicate_examples_display_composite_key_fields():
    app = start()
    upload(app, [b"id,line,v\n0007, 2 ,A\n0007, 2 ,B\n", b"id,line,v\n0007, 2 ,A\n"])
    next(widget for widget in app.multiselect if widget.label == "Default business key").set_value(["id", "line"]).run()
    app.button(key="ui_submit").click().run()
    assert not app.exception
    examples = next(table.value for table in app.dataframe if 'Key 1: "id"' in table.value.columns)
    assert examples.iloc[0].tolist() == ['"0007"', '" 2 "']


def test_reset_discards_mapping_and_approval():
    app = start()
    upload(app, [b"id,amount\n1,10\n", b"id,total\n1,11\n"])
    choose_key(app)
    app.checkbox[0].check().run()
    app.selectbox[1].set_value("total").run()
    app.button(key="ui_submit").click().run()
    next(button for button in app.button if button.label == "Approve this comparison").click().run()
    assert app.session_state["ui_approvals"] == {(1, 2)}
    app.button(key="reset").click().run()
    assert not app.exception
    result_is_hidden(app)
    assert "ui_approvals" not in app.session_state
    assert all(widget.value is None for widget in app.file_uploader)
    upload(app, [b"id,amount\n1,10\n", b"id,total\n1,11\n"])
    choose_key(app)
    assert not app.checkbox[0].value
    app.button(key="ui_submit").click().run()
    pair = app.session_state["ui_result"].transitions[0].comparison
    assert pair.status == ComparisonStatus.AWAITING_CONFIRMATION
    assert pair.comparable_columns == ()


def test_history_survives_session_and_rerenders_without_duplicate_runs(test_store):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    app.button(key="ui_submit").click().run()
    assert not app.exception
    case = test_store.list_cases()[0]
    app.run()
    app.run()
    assert len(test_store.list_runs(case.id)) == 1
    assert [event.kind for event in test_store.list_activity(case.id)] == ["run_saved", "case_created"]

    reopened = start()
    assert all(widget.value is None for widget in reopened.file_uploader)
    assert any("First observed record-level divergence" in item.value for item in reopened.text)
    reopened.button(key="reset").click().run()
    assert len(test_store.list_runs(case.id)) == 1
    reopened.radio(key="ui_mode").set_value("Synthetic demo").run()
    reopened.button(key="ui_submit").click().run()
    assert not reopened.exception
    assert len(test_store.list_runs(case.id)) == 2


def test_schema_approval_saves_one_new_attempt_and_one_event(test_store):
    app = start()
    upload(app, [b"id,v\n0007,A\n", b"id,v,extra\n0007,B,X\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    case_id = test_store.list_cases()[0].id
    pending = test_store.list_runs(case_id)[0]
    assert pending.status == "awaiting_confirmation"
    next(button for button in app.button if button.label == "Approve this comparison").click().run()
    assert not app.exception
    approved, previous = test_store.list_runs(case_id)
    assert approved.status == "incomplete"
    assert previous == pending
    app.run()
    assert len(test_store.list_runs(case_id)) == 2
    decisions = [event for event in test_store.list_activity(case_id) if event.kind == "schema_approved"]
    assert len(decisions) == 1 and decisions[0].run_id == approved.id


def test_invalid_csv_attempt_is_saved_only_on_explicit_action(test_store):
    app = start()
    upload(app, [b"id,v\n1,A\n", b"id,v\n1\n"])
    case_id = test_store.list_cases()[0].id
    assert test_store.list_runs(case_id) == []
    app.button(key="ui_record_blocked").click().run()
    app.run()
    assert not app.exception
    run, = test_store.list_runs(case_id)
    assert run.status == "blocked"
    assert "header has 2" in test_store.get_run(case_id, run.id).result["validation_issue"]


def test_sidebar_case_creation_and_case_details(test_store):
    app = start()
    next(item for item in app.text_input if item.label == "New case name").set_value("Orders review")
    next(item for item in app.button if item.label == "Create case").click().run()
    assert not app.exception
    case = next(item for item in test_store.list_cases() if item.name == "Orders review")
    assert app.selectbox(key="history_case").value == case.id
    next(item for item in app.selectbox if item.label == "Case status").set_value("Resolved")
    next(item for item in app.text_area if item.label == "Resolution notes").set_value("Verified upstream join")
    next(item for item in app.text_area if item.label == "Corrective action").set_value("Corrected join predicate")
    next(item for item in app.button if item.label == "Save case details").click().run()
    stored = next(item for item in test_store.list_cases() if item.id == case.id)
    assert (stored.status, stored.resolution_notes, stored.corrective_action) == (
        "Resolved", "Verified upstream join", "Corrected join predicate",
    )


def test_save_failure_is_visible_and_does_not_claim_a_run_was_saved(test_store, monkeypatch):
    app = start()
    case_id = test_store.list_cases()[0].id
    app.radio(key="ui_mode").set_value("Synthetic demo").run()

    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("synthetic failure")

    monkeypatch.setattr(history.HistoryStore, "save_run", unavailable)
    app.button(key="ui_submit").click().run()
    assert not app.exception
    assert "ui_result" in app.session_state and "ui_saved_run" not in app.session_state
    assert any("run was not saved" in error.value for error in app.error)
    assert not any("Run saved" in item.value for item in app.success)
    assert test_store.list_runs(case_id) == []


def test_saved_run_comparison_and_confirmed_deletion(test_store):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    app.button(key="ui_submit").click().run()
    app.button(key="ui_submit").click().run()
    case_id = test_store.list_cases()[0].id
    latest, earlier = test_store.list_runs(case_id)
    app.selectbox(key=f"history_run_{case_id}").set_value(latest.id).run()
    next(item for item in app.selectbox if item.label == "Compare with another run").set_value(earlier.id).run()
    assert not app.exception
    assert any(latest.id in item.value for item in app.text)
    assert any(earlier.id in item.value for item in app.text)

    delete = app.button(key=f"history_delete_{latest.id}")
    assert delete.proto.disabled
    app.checkbox(key=f"history_confirm_delete_{latest.id}").check().run()
    app.button(key=f"history_delete_{latest.id}").click().run()
    assert not app.exception
    assert [run.id for run in test_store.list_runs(case_id)] == [earlier.id]
    assert sum(item.kind == "run_deleted" for item in test_store.list_activity(case_id)) == 1


def test_case_switch_discards_pending_approval_and_old_run_action(test_store):
    second = test_store.create_case("Second case")
    first = next(item.id for item in test_store.list_cases() if item.id != second)
    app = start()
    app.selectbox(key="history_case").set_value(first).run()
    upload(app, [b"id,v\n1,A\n", b"id,v,extra\n1,B,X\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    assert test_store.list_runs(first)[0].status == "awaiting_confirmation"

    app.selectbox(key="history_case").set_value(second)
    next(button for button in app.button if button.label == "Approve this comparison").click().run()
    assert not app.exception
    result_is_hidden(app)
    assert test_store.list_runs(second) == []
    assert [item.kind for item in test_store.list_activity(first)] == ["run_saved", "case_created"]

    app.selectbox(key="history_case").set_value(first)
    app.button(key="ui_submit").click().run()
    assert not app.exception
    result_is_hidden(app)
    assert len(test_store.list_runs(first)) == 1

    app.button(key="ui_submit").click().run()
    assert not app.exception
    assert len(test_store.list_runs(first)) == 2
    assert all(item.status == "awaiting_confirmation" for item in test_store.list_runs(first))


def test_case_switch_discards_old_blocked_input_action(test_store):
    second = test_store.create_case("Second case")
    first = next(item.id for item in test_store.list_cases() if item.id != second)
    app = start()
    app.selectbox(key="history_case").set_value(first).run()
    upload(app, [b"id,v\n1,A\n", b"id,v\n1\n"])
    app.selectbox(key="history_case").set_value(second)
    app.button(key="ui_record_blocked").click().run()
    assert not app.exception
    assert test_store.list_runs(first) == test_store.list_runs(second) == []


def test_saved_run_comparison_discloses_differences_and_unavailable_counts(test_store):
    app = start()
    upload(app, [b"id,zone,v\n1,A,A\n2,A,B\n", b"id,zone,v\n1,A,A\n2,A,B\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    next(widget for widget in app.multiselect if widget.label == "Default business key").set_value(["zone"]).run()
    app.button(key="ui_submit").click().run()
    case = test_store.list_cases()[0]
    blocked, completed = test_store.list_runs(case.id)
    app.selectbox(key=f"history_run_{case.id}").set_value(blocked.id).run()
    next(item for item in app.selectbox if item.label == "Compare with another run").set_value(completed.id).run()
    assert not app.exception
    assert any("input equivalence cannot be verified" in item.value for item in app.caption)
    assert any("selected business keys" in item.value and "comparison coverage" in item.value for item in app.text)
    tables = [item.value for item in app.dataframe if "Coverage" in item.value.columns]
    assert tables[0].iloc[0]["Changed"] == "Not calculated"
    assert tables[1].iloc[0]["Changed"] == "0"
    assert test_store.get_run(case.id, blocked.id).result["transitions"][0]["counts"] is None


def test_blocked_upload_order_retains_attempted_positions_and_sizes(test_store):
    app = start()
    upload(app, [b"id,v\n1,A\n", b"id,v\n1,B\n"])
    app.number_input(key="ui_position_1").set_value(1).run()
    app.button(key="ui_record_blocked").click().run()
    assert not app.exception
    case_id = test_store.list_cases()[0].id
    run, = test_store.list_runs(case_id)
    saved = test_store.get_run(case_id, run.id)
    assert saved.status == "blocked"
    assert [item["position"] for item in saved.result["checkpoints"]] == [1, 1]
    assert [item["byte_count"] for item in saved.result["checkpoints"]] == [9, 9]


def test_old_case_form_cannot_update_newly_selected_case(test_store):
    second = test_store.create_case("Second case")
    first = next(item.id for item in test_store.list_cases() if item.id != second)
    app = start()
    app.selectbox(key="history_case").set_value(first).run()
    app.selectbox(key="history_case").set_value(second)
    next(item for item in app.selectbox if item.label == "Case status").set_value("Closed")
    next(item for item in app.text_area if item.label == "Resolution notes").set_value("Old case draft")
    next(item for item in app.button if item.label == "Save case details").click().run()
    assert not app.exception
    assert all(case.status == "Open" and not case.resolution_notes for case in test_store.list_cases())
    assert [item.kind for item in test_store.list_activity(second)] == ["case_created"]
