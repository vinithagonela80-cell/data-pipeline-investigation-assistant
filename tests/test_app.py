from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest

from streamlit.testing.v1 import AppTest

from pipeline_investigation import history, history_ui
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


def test_live_and_saved_partial_coverage_keep_endpoint_separate(test_store):
    app = start()
    app.number_input(key="ui_count").set_value(3).run()
    upload(app, [b"id,v\n1,A\n", b"id,v\n1,A\n1,B\n", b"id,v\n1,C\n"])
    choose_key(app)
    app.button(key="ui_submit").click().run()
    assert not app.exception
    assert any(item.value == "Investigation outcome: Partial coverage" for item in app.text)
    assert any("cannot be localized" in item.value for item in app.text)
    assert app.session_state["ui_result"].first_record_divergence is None
    case_id = test_store.list_cases()[0].id
    assert test_store.list_runs(case_id)[0].status == "incomplete"
    rows = next(item.value for item in app.dataframe if "Coverage" in item.value.columns)
    assert rows["Changed"].tolist() == ["Not calculated", "Not calculated", "1"]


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


def prepare_exports(app):
    next(item for item in app.button if item.label == "Prepare PDF and CSV").click().run()


def test_case_edits_and_run_deletion_clear_prepared_exports(test_store):
    case = test_store.list_cases()[0]
    earlier = test_store.save_blocked_input(case.id, "Synthetic earlier validation reason")
    latest = test_store.save_blocked_input(case.id, "Synthetic latest validation reason")
    app = start()
    app.selectbox(key=f"history_run_{case.id}").set_value(latest).run()
    prepare_exports(app)
    assert len(app.download_button) == 2
    original_run = test_store.get_run(case.id, latest)
    events = test_store.list_activity(case.id)

    next(item for item in app.text_area if item.label == "Resolution notes").set_value("Reviewed synthetic evidence")
    next(item for item in app.button if item.label == "Save case details").click().run()
    assert not app.exception
    assert not app.download_button and "ui_prepared_export" not in app.session_state
    assert len(test_store.list_activity(case.id)) == len(events) + 1
    prepare_exports(app)
    updated_case = test_store.get_case(case.id)
    assert app.session_state["ui_prepared_export"][0] == (case.id, latest, updated_case.updated_at)
    assert test_store.get_run(case.id, latest) == original_run

    app.checkbox(key=f"history_confirm_delete_{latest}").check().run()
    app.button(key=f"history_delete_{latest}").click().run()
    assert not app.exception
    assert not app.download_button and "ui_prepared_export" not in app.session_state
    assert [run.id for run in test_store.list_runs(case.id)] == [earlier]
    assert [event.detail["run_id"] for event in test_store.list_activity(case.id)
            if event.kind == "run_deleted"] == [latest]
    prepare_exports(app)
    identity, _, csv_data = app.session_state["ui_prepared_export"]
    assert identity[:2] == (case.id, earlier)
    assert earlier.encode() in csv_data and latest.encode() not in csv_data


@pytest.mark.parametrize("other_session", [False, True])
def test_deleting_current_saved_run_leaves_live_result_unsaved(test_store, other_session):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    app.button(key="ui_submit").click().run()
    case_id = test_store.list_cases()[0].id
    run, = test_store.list_runs(case_id)
    result = app.session_state["ui_result"]
    deleting_session = start() if other_session else app
    prepare_exports(app)
    assert len(app.download_button) == 2

    deleting_session.checkbox(key=f"history_confirm_delete_{run.id}").check().run()
    deleting_session.button(key=f"history_delete_{run.id}").click().run()
    if other_session:
        app.run()
    assert not app.exception
    assert app.session_state["ui_result"] == result
    assert "ui_saved_run" not in app.session_state
    assert "ui_prepared_export" not in app.session_state and not app.download_button
    assert any("saved run was deleted" in item.value for item in app.info)
    assert not any(item.value == "Run saved to the active case." for item in app.success)
    assert not any("select this saved run" in item.value for item in app.caption)
    app.run()
    assert test_store.list_runs(case_id) == []
    assert sum(event.kind == "run_deleted" for event in test_store.list_activity(case_id)) == 1


def test_history_read_failure_discards_prepared_downloads(test_store, monkeypatch):
    case = test_store.list_cases()[0]
    run_id = test_store.save_blocked_input(case.id, "Synthetic validation reason")
    original_runs = test_store.list_runs(case.id)
    original_events = test_store.list_activity(case.id)
    app = start()
    prepare_exports(app)
    assert len(app.download_button) == 2

    def unavailable(*args):
        raise sqlite3.OperationalError("synthetic read failure")

    with monkeypatch.context() as failure:
        failure.setattr(history.HistoryStore, "get_run", unavailable)
        app.run()
        assert not app.exception
        assert any("Saved history could not be loaded" in item.value for item in app.error)
        assert not app.download_button and "ui_prepared_export" not in app.session_state
    app.run()
    assert not app.download_button
    prepare_exports(app)
    assert app.session_state["ui_prepared_export"][0][:2] == (case.id, run_id)
    assert test_store.list_runs(case.id) == original_runs
    assert test_store.list_activity(case.id) == original_events


def test_failed_export_preparation_clears_both_downloads(test_store, monkeypatch):
    case = test_store.list_cases()[0]
    test_store.save_blocked_input(case.id, "Synthetic validation reason")
    original_runs = test_store.list_runs(case.id)
    original_events = test_store.list_activity(case.id)
    app = start()
    prepare_exports(app)
    assert len(app.download_button) == 2

    def too_large(*args):
        raise history_ui.ExportError("The export exceeds the 2 MiB file limit.")

    monkeypatch.setattr(history_ui, "generate_csv", too_large)
    prepare_exports(app)
    assert not app.exception
    assert any("2 MiB file limit" in item.value for item in app.error)
    assert not app.download_button and "ui_prepared_export" not in app.session_state
    assert test_store.list_runs(case.id) == original_runs
    assert test_store.list_activity(case.id) == original_events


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


def test_checkpoint_reduction_preserves_order_and_clears_results_and_schema_settings(test_store):
    app = start()
    app.number_input(key="ui_count").set_value(3).run()
    for slot, position in enumerate((3, 2, 1)):
        app.number_input(key=f"ui_position_{slot}").set_value(position)
    upload(app, [b"id,total\n1,12\n", b"id,amount\n1,11\n", b"id,amount\n1,10\n"])
    choose_key(app)
    next(widget for widget in app.checkbox if widget.key.endswith("_2_3_mapping")).check().run()
    next(widget for widget in app.selectbox if (widget.key or "").endswith("_2_3_column_1")).set_value("total").run()
    app.button(key="ui_submit").click().run()
    app.button(key="ui_approve_(2, 3)_False").click().run()
    result = app.session_state["ui_result"]
    assert [item.name for item in result.checkpoints] == ["Checkpoint 3", "Checkpoint 2", "Checkpoint 1"]
    assert result.transitions[1].settings.column_mapping == {"amount": "total"}
    assert app.session_state["ui_approvals"] == {(2, 3)}
    case_id = test_store.list_cases()[0].id
    earlier_runs = test_store.list_runs(case_id)

    app.number_input(key="ui_count").set_value(2).run()
    assert not app.exception
    assert [app.number_input(key=f"ui_position_{slot}").value for slot in range(2)] == [2, 1]
    assert [item.name for item in app.session_state["ui_previews"]] == ["Checkpoint 2", "Checkpoint 1"]
    result_is_hidden(app)
    assert not app.session_state.get("ui_approvals")
    assert not any(widget.value for widget in app.checkbox if widget.label == "Map renamed columns manually")
    assert test_store.list_runs(case_id) == earlier_runs

    choose_key(app)
    app.button(key="ui_submit").click().run()
    adjacent = app.session_state["ui_result"].transitions[0]
    assert adjacent.settings.column_mapping == {}
    assert adjacent.comparison.status is ComparisonStatus.AWAITING_CONFIRMATION
    assert len(test_store.list_runs(case_id)) == len(earlier_runs) + 1


def test_checkpoint_reduction_keeps_ambiguous_retained_positions_blocked():
    app = start()
    app.number_input(key="ui_count").set_value(3).run()
    for slot, position in enumerate((3, 3, 1)):
        app.number_input(key=f"ui_position_{slot}").set_value(position)
    upload(app, [b"id,v\n1,A\n", b"id,v\n1,B\n", b"id,v\n1,C\n"])
    assert any("Assign a distinct position" in item.value for item in app.text)

    app.number_input(key="ui_count").set_value(2).run()
    assert not app.exception
    assert any("Assign a distinct position" in item.value for item in app.text)
    result_is_hidden(app)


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


def test_consecutive_case_saves_persist_latest_fields_and_log_each_change(test_store):
    app = start()
    case_id = test_store.list_cases()[0].id
    changes = (
        ("In Progress", "Inspected synthetic source", "Compare checkpoints"),
        ("Resolved", "Confirmed synthetic discrepancy", "Verified correction"),
        ("Closed", "Reviewed final evidence", "Closed review"),
    )
    for status, notes, action in changes:
        next(item for item in app.selectbox if item.label == "Case status").set_value(status)
        next(item for item in app.text_area if item.label == "Resolution notes").set_value(notes)
        next(item for item in app.text_area if item.label == "Corrective action").set_value(action)
        next(item for item in app.button if item.label == "Save case details").click().run()
        assert not app.exception
        case = test_store.get_case(case_id)
        assert (case.status, case.resolution_notes, case.corrective_action) == (status, notes, action)
        assert [item.value for item in app.success].count("Case details saved.") == 1

    events = test_store.list_activity(case_id)
    assert [(event.kind, event.detail) for event in reversed(events)] == [
        ("case_created", {}),
        ("status_changed", {"from": "Open", "to": "In Progress"}),
        ("resolution_changed", {"fields": ["resolution_notes", "corrective_action"]}),
        ("status_changed", {"from": "In Progress", "to": "Resolved"}),
        ("resolution_changed", {"fields": ["resolution_notes", "corrective_action"]}),
        ("status_changed", {"from": "Resolved", "to": "Closed"}),
        ("resolution_changed", {"fields": ["resolution_notes", "corrective_action"]}),
    ]
    next(item for item in app.button if item.label == "Save case details").click().run()
    assert not app.exception
    assert [item.value for item in app.success] == ["Case details are already up to date."]
    app.run()
    assert not app.success
    assert test_store.list_activity(case_id) == events


def test_stale_case_edit_warns_and_preserves_newer_values(test_store):
    current, stale = start(), start()
    case_id = test_store.list_cases()[0].id

    def submit(app, status, notes, action):
        next(item for item in app.selectbox if item.label == "Case status").set_value(status)
        next(item for item in app.text_area if item.label == "Resolution notes").set_value(notes)
        next(item for item in app.text_area if item.label == "Corrective action").set_value(action)
        next(item for item in app.button if item.label == "Save case details").click().run()
        assert not app.exception

    submit(current, "In Progress", "Newer notes", "Newer action")
    saved = test_store.get_case(case_id)
    events = test_store.list_activity(case_id)
    submit(stale, "Resolved", "Stale notes", "Stale action")
    assert test_store.get_case(case_id) == saved
    assert test_store.list_activity(case_id) == events
    assert any("Case details changed since this form was opened" in item.value for item in stale.warning)
    assert not stale.success
    assert next(item for item in stale.text_area if item.label == "Resolution notes").value == "Newer notes"

    submit(stale, "Resolved", "Reviewed the latest notes", "Verified the latest action")
    updated = test_store.get_case(case_id)
    assert (updated.status, updated.resolution_notes, updated.corrective_action) == (
        "Resolved", "Reviewed the latest notes", "Verified the latest action",
    )
    assert len(test_store.list_activity(case_id)) == len(events) + 2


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


def test_demo_context_is_inert_session_only_and_live_indicators_refresh(test_store):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    context = lambda: [widget for widget in app.text_area if widget.label == "Optional snippet"]
    context()[1].set_value("SELECT * FROM a JOIN b ON a.id=b.id -- synthetic-context-marker").run()
    assert any("Text indicators: Joins" == element.value for element in app.text)
    app.button(key="ui_submit").click().run()
    assert not app.exception
    assert any("Missing keys (earlier checkpoint only): 1." == item.value for item in app.text)
    case_id = test_store.list_cases()[0].id
    run, = test_store.list_runs(case_id)
    saved = test_store.get_run(case_id, run.id)
    retained = saved.result["guidance"][1]["suggestions"]
    assert {item["rule"] for item in retained} == {"missing_keys", "additional_keys", "changed_values", "empty_cells"}

    context()[1].set_value("SELECT * FROM a WHERE active = 1").run()
    assert not app.exception
    assert any("Text indicators: Filters" == item.value for item in app.text)
    assert not any("Text indicators: Joins" == item.value for item in app.text)
    assert test_store.list_runs(case_id) == [run]
    assert b"synthetic-context-marker" not in test_store.path.read_bytes()

    next(widget for widget in app.multiselect if widget.label == "Default business key").set_value(["shipping_zone"]).run()
    result_is_hidden(app)
    assert all(not widget.value for widget in context())
    assert not any(item.value.startswith("Text indicators:") for item in app.text)


def test_legacy_history_opens_without_saved_guidance(test_store):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    app.button(key="ui_submit").click().run()
    case = test_store.list_cases()[0]
    run, = test_store.list_runs(case.id)
    legacy = test_store.get_run(case.id, run.id).result
    legacy.pop("guidance")
    with closing(sqlite3.connect(test_store.path)) as db, db:
        db.execute("UPDATE runs SET result_json = ? WHERE id = ?", (json.dumps(legacy), run.id))
    reopened = start()
    assert any("Guidance was not retained for this earlier run." == item.value for item in reopened.info)
    assert any(run.id in item.value for item in reopened.text)


def test_saved_guidance_opens_in_history_without_live_results(test_store):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    app.button(key="ui_submit").click().run()
    reopened = start()
    result_is_hidden(reopened)
    labels = [item.label for item in reopened.expander]
    assert labels.index("Saved guidance for transition 2") < labels.index("Saved schemas, settings and masked evidence")
    panel = next(item for item in reopened.expander if item.label == "Saved guidance for transition 2")
    assert panel.proto.expanded
    assert any(item.value == "Missing keys (earlier checkpoint only): 1." for item in reopened.text)
    assert any(item.value == "Retained changed cells: 1 became empty, 0 became nonempty." for item in reopened.text)
    case_id = test_store.list_cases()[0].id
    assert len(test_store.list_runs(case_id)) == 1


def test_context_language_change_clears_snippet_without_creating_run(test_store):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    first_context = next(item for item in app.text_area if item.label == "Optional snippet")
    first_context.set_value("SELECT * FROM a JOIN b ON a.id=b.id").run()
    assert any(item.value == "Text indicators: Joins" for item in app.text)
    next(item for item in app.selectbox if item.label == "Language").set_value("PySpark").run()
    assert not app.exception
    assert not next(item for item in app.text_area if item.label == "Optional snippet").value
    assert not any(item.value.startswith("Text indicators:") for item in app.text)
    case_id = test_store.list_cases()[0].id
    assert test_store.list_runs(case_id) == []
    assert [event.kind for event in test_store.list_activity(case_id)] == ["case_created"]


def test_schema_approval_clears_its_snippet_and_retains_pending_attempt(test_store):
    app = start()
    upload(app, [b"id,v\n1,A\n", b"id,v,extra\n1,B,X\n"])
    choose_key(app)
    next(item for item in app.text_area if item.label == "Optional snippet").set_value("SELECT * FROM t WHERE active=1").run()
    app.button(key="ui_submit").click().run()
    status = app.session_state["ui_result"].transitions[0].comparison.status
    assert status == ComparisonStatus.AWAITING_CONFIRMATION
    next(item for item in app.button if item.label == "Approve this comparison").click().run()
    assert not app.exception
    assert not next(item for item in app.text_area if item.label == "Optional snippet").value
    assert not any(item.value.startswith("Text indicators:") for item in app.text)
    case_id = test_store.list_cases()[0].id
    app.run()
    assert [run.status for run in test_store.list_runs(case_id)] == ["incomplete", "awaiting_confirmation"]
    assert sum(event.kind == "schema_approved" for event in test_store.list_activity(case_id)) == 1


def test_context_is_invalidated_when_switching_cases(test_store):
    first = test_store.list_cases()[0].id
    second = test_store.create_case("Other synthetic case")
    app = start()
    app.selectbox(key="history_case").set_value(first).run()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    next(item for item in app.text_area if item.label == "Optional snippet").set_value("SELECT * FROM t WHERE active=1").run()
    app.selectbox(key="history_case").set_value(second).run()
    assert not app.exception
    assert all(not item.value for item in app.text_area if item.label == "Optional snippet")
    assert not any(item.value.startswith("Text indicators:") for item in app.text)
    assert test_store.list_runs(first) == test_store.list_runs(second) == []


def test_saved_exports_reopen_without_uploads_or_history_changes(test_store):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    app.button(key="ui_submit").click().run()
    case = test_store.list_cases()[0]
    run, = test_store.list_runs(case.id)
    original = test_store.get_run(case.id, run.id)
    events = test_store.list_activity(case.id)
    reopened = start()
    assert all(widget.value is None for widget in reopened.file_uploader)
    next(item for item in reopened.button if item.label == "Prepare PDF and CSV").click().run()
    assert not reopened.exception
    assert [item.label for item in reopened.download_button] == [
        "Download investigation PDF", "Download findings CSV",
    ]
    identity, pdf, csv = reopened.session_state["ui_prepared_export"]
    assert identity[:2] == (case.id, run.id)
    assert pdf.startswith(b"%PDF-") and run.id.encode() in csv
    reopened.run()
    assert test_store.list_runs(case.id) == [run]
    assert test_store.get_run(case.id, run.id) == original
    assert test_store.list_activity(case.id) == events


def test_switching_runs_and_cases_invalidates_prepared_exports(test_store):
    app = start()
    app.radio(key="ui_mode").set_value("Synthetic demo").run()
    app.button(key="ui_submit").click().run()
    app.button(key="ui_submit").click().run()
    case = test_store.list_cases()[0]
    latest, earlier = test_store.list_runs(case.id)
    app.selectbox(key=f"history_run_{case.id}").set_value(latest.id).run()
    next(item for item in app.button if item.label == "Prepare PDF and CSV").click().run()
    assert app.session_state["ui_prepared_export"][0][:2] == (case.id, latest.id)
    app.selectbox(key=f"history_run_{case.id}").set_value(earlier.id)
    next(item for item in app.button if item.label == "Prepare PDF and CSV").click().run()
    assert not app.exception
    assert not app.download_button and "ui_prepared_export" not in app.session_state
    next(item for item in app.button if item.label == "Prepare PDF and CSV").click().run()
    assert app.session_state["ui_prepared_export"][0][:2] == (case.id, earlier.id)
    second = test_store.create_case("Other synthetic case")
    app.run()
    app.selectbox(key="history_case").set_value(second).run()
    assert not app.exception
    assert not app.download_button and "ui_prepared_export" not in app.session_state
    assert test_store.list_runs(second) == []
