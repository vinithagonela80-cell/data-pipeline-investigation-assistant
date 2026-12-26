from pathlib import Path

from streamlit.testing.v1 import AppTest

from pipeline_investigation.models import ComparisonStatus, RecordCounts


APP = Path(__file__).resolve().parents[1] / "app.py"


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
