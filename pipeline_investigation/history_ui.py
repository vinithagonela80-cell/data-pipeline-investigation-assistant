"""Streamlit case selection and read-only views over retained run evidence."""

import sqlite3

from reportlab.pdfbase.pdfdoc import PDFError
from reportlab.platypus.doctemplate import LayoutError
import streamlit as st

from .guidance_ui import show_guidance
from .history import CASE_STATUSES, CaseEditConflict, HistoryError, saved_record_summary
from .investigation import OUTCOME_LABELS
from .reporting import ExportError, download_names, generate_csv, generate_pdf


STORAGE_ERRORS = (OSError, sqlite3.Error, HistoryError)
STORAGE_FAILURE = "Local history is unavailable. Check that local application storage is writable."
STATUS_LABELS = {
    "completed": "Completed",
    "incomplete": "Incomplete",
    "blocked": "Blocked",
    "awaiting_confirmation": "Awaiting schema confirmation",
    "presence_only": "Key presence only",
}
ACTIVITY_LABELS = {
    "case_created": "Case created",
    "run_saved": "Run saved",
    "schema_approved": "Schema comparison approved",
    "status_changed": "Case status changed",
    "resolution_changed": "Resolution updated",
    "run_deleted": "Run deleted",
}


def choose_case(store):
    with st.sidebar:
        st.header("Investigation case")
        st.caption("Use labels and notes that contain no personal data or secrets.")
        with st.form("new_case"):
            name = st.text_input("New case name", max_chars=120)
            create = st.form_submit_button("Create case")
        if create:
            try:
                st.session_state["history_case"] = store.create_case(name)
            except HistoryError as exc:
                st.error(str(exc))
            except STORAGE_ERRORS:
                st.error("Case could not be created.")
        cases = {case.id: case for case in store.list_cases()}
        selected = st.selectbox(
            "Active case", (None, *cases), index=1 if cases else 0,
            format_func=lambda value: f"{cases[value].name} · {value[:8]}" if value else "Select a case",
            key="history_case",
        )
        return cases.get(selected)


def _request_case_details_save(case):
    st.session_state["history_case_details_request"] = case


def show_history(store, case):
    submitted_case = st.session_state.pop("history_case_details_request", None)
    st.header("Case history")
    st.caption("Saved runs contain masked summaries. Re-upload the original CSVs for a new comparison.")
    if case is None:
        st.session_state.pop("ui_prepared_export", None)
        st.info("Create or select a case to view its history.")
        return
    case = store.get_case(case.id)
    st.text(f"Case: {case.name} · {case.id}")
    st.text(f"Created: {case.created_at} UTC")

    with st.form(f"case_details_{case.id}"):
        status = st.selectbox("Case status", CASE_STATUSES, index=CASE_STATUSES.index(case.status))
        notes = st.text_area("Resolution notes", value=case.resolution_notes, max_chars=2000)
        action = st.text_area("Corrective action", value=case.corrective_action, max_chars=2000)
        st.form_submit_button("Save case details", on_click=_request_case_details_save, args=(case,))

    if submitted_case is not None and submitted_case.id == case.id:
        try:
            changed = store.update_case(case.id, status, notes, action, expected_case=submitted_case)
        except CaseEditConflict:
            st.session_state["history_case_details_conflict"] = case.id
            st.rerun()
        except STORAGE_ERRORS:
            st.error("Case details could not be saved.")
        else:
            if changed:
                # Rebuild the form with the persisted defaults before it accepts another edit.
                st.session_state["history_case_details_saved"] = case.id
                st.rerun()
            st.success("Case details are already up to date.")

    if st.session_state.pop("history_case_details_conflict", None) == case.id:
        st.warning("Case details changed since this form was opened. Review the latest values and submit your edits again.")
    if st.session_state.pop("history_case_details_saved", None) == case.id:
        st.success("Case details saved.")

    runs = {run.id: run for run in store.list_runs(case.id)}
    events = store.list_activity(case.id)
    if st.session_state.pop("history_deleted", None) == case.id:
        st.success("Saved run deleted.")
    if runs:
        _show_saved_runs(store, case, runs)
    else:
        st.session_state.pop("ui_prepared_export", None)
        st.info("This case has no saved runs.")

    st.subheader("Activity")
    st.dataframe([
        {
            "Time (UTC)": event.created_at,
            "Event": ACTIVITY_LABELS[event.kind],
            "Run": event.run_id or event.detail.get("deleted_run_id"),
            "Details": _activity_detail(event.detail),
        }
        for event in events
    ], hide_index=True)


def _activity_detail(detail):
    if "from" in detail:
        return f"{detail['from']} → {detail['to']}"
    if "fields" in detail:
        return ", ".join(field.replace("_", " ") for field in detail["fields"])
    if "status" in detail:
        return f"At save: {OUTCOME_LABELS[detail['status']]}"
    if "before_position" in detail:
        return f"Checkpoint {detail['before_position']} → {detail['after_position']}"
    return detail.get("run_id", "")


def _show_saved_runs(store, case, runs):
    st.subheader("Saved runs")

    def run_label(run_id):
        run = runs[run_id]
        return f"{run.created_at} · {OUTCOME_LABELS[run.status]} · {run_id[:8]}"

    selected = st.selectbox("Saved run", tuple(runs), format_func=run_label, key=f"history_run_{case.id}")
    selected_run = store.get_run(case.id, selected)
    downloads = st.container()
    alternatives = tuple(run_id for run_id in runs if run_id != selected)
    compare = st.selectbox(
        "Compare with another run", (None, *alternatives),
        format_func=lambda run_id: run_label(run_id) if run_id else "No comparison",
        key=f"history_compare_{case.id}_{selected}",
    ) if alternatives else None
    if compare:
        first, second = selected_run, store.get_run(case.id, compare)
        st.caption(
            "Saved summaries are shown side by side. Original CSVs were not retained, "
            "so input equivalence cannot be verified."
        )
        differences = _recorded_differences(first.result, second.result)
        if differences:
            st.text("Recorded differences: " + ", ".join(differences) + ".")
        for column, run in zip(st.columns(2), (first, second), strict=True):
            with column:
                _show_run(run)
    else:
        _show_run(selected_run)

    with downloads:
        _show_downloads(case, selected_run)

    with st.expander("Delete a saved run"):
        confirmed = st.checkbox("Confirm deletion of this saved run", key=f"history_confirm_delete_{selected}")
        if st.button("Delete selected run", disabled=not confirmed, key=f"history_delete_{selected}") and confirmed:
            try:
                store.delete_run(case.id, selected)
            except STORAGE_ERRORS:
                st.error("The run could not be deleted.")
            else:
                st.session_state.pop("ui_prepared_export", None)
                st.session_state["history_deleted"] = case.id
                st.rerun()


def _show_downloads(case, run):
    signature = (case.id, run.id, case.updated_at)
    prepared = st.session_state.get("ui_prepared_export")
    if prepared is not None and prepared[0] != signature:
        st.session_state.pop("ui_prepared_export")
        prepared = None
    st.caption("Exports use the selected saved run and exclude raw record values and snippets.")
    if st.button("Prepare PDF and CSV", key=f"prepare_export_{case.id}_{run.id}_{case.updated_at}"):
        st.session_state.pop("ui_prepared_export", None)
        prepared = None
        try:
            pdf = generate_pdf(case, run)
            csv_data = generate_csv(case, run)
        except ExportError as exc:
            st.error(str(exc))
        except (LayoutError, OSError, PDFError):
            st.error("Could not prepare the saved investigation exports.")
        else:
            prepared = (signature, pdf, csv_data)
            st.session_state["ui_prepared_export"] = prepared

    if prepared is not None:
        pdf_name, csv_name = download_names(run.id)
        pdf_column, csv_column = st.columns(2)
        pdf_column.download_button(
            "Download investigation PDF", prepared[1], file_name=pdf_name,
            mime="application/pdf", on_click="ignore",
        )
        csv_column.download_button(
            "Download findings CSV", prepared[2], file_name=csv_name,
            mime="text/csv", on_click="ignore",
        )


def _recorded_differences(first, second):
    def signature(result):
        pairs = [*result["transitions"]]
        if result["source_to_final"] is not None:
            pairs.append(result["source_to_final"])
        return {
            "checkpoint metadata": result["checkpoints"],
            "selected business keys": [item["settings"]["key_columns"] for item in pairs],
            "column mappings": [sorted(item["settings"]["column_mapping"]) for item in pairs],
            "schema decisions": [item["settings"]["confirm_schema"] for item in pairs],
            "comparison coverage": [
                (item["status"], item["schema"], (item["counts"] or {}).get("changed") is not None)
                for item in pairs
            ],
        }
    before, after = signature(first), signature(second)
    return [label for label in before if before[label] != after[label]]


def _count_label(value):
    return "Not calculated" if value is None else str(value)


def _show_run(run):
    result = run.result
    st.text(f"{OUTCOME_LABELS[run.status]} · {run.created_at} UTC")
    st.text(f"Run ID: {run.id} · Result version {run.result_version}")
    if "validation_issue" in result:
        st.text(result["validation_issue"])
    else:
        st.text(saved_record_summary(result))
        structural = result["first_structural_divergence"]
        st.text(
            f"First structural divergence: transition {structural['transition_number']}."
            if structural else "Structural divergence: none observed."
        )
        gaps = result["unresolved_record_transitions"]
        if gaps:
            st.warning("Record coverage gaps at adjacent transitions " + ", ".join(map(str, gaps)) + ".")

    if "guidance" in result:
        show_guidance(result["guidance"], [item["name"] for item in result["checkpoints"]], saved=True)
    elif result["transitions"]:
        st.info("Guidance was not retained for this earlier run.")
    else:
        st.caption("Transition guidance is unavailable for this blocked input attempt.")

    st.dataframe([
        {
            "Position": checkpoint.get("position", index), "Checkpoint": checkpoint["name"],
            "Rows": _count_label(checkpoint.get("row_count")),
            "Bytes": checkpoint["byte_count"],
        }
        for index, checkpoint in enumerate(result["checkpoints"], start=1)
    ], hide_index=True)
    if result["transitions"]:
        _show_comparisons(result)


def _show_comparisons(result):
    comparisons = [(f"Transition {index}", item) for index, item in enumerate(result["transitions"], start=1)]
    comparisons.append(("Source-to-final summary", result["source_to_final"]))
    st.dataframe([
        {
            "Comparison": label,
            "Coverage": STATUS_LABELS[item["status"]],
            **{
                key.title(): _count_label((item["counts"] or {}).get(key))
                for key in ("missing", "additional", "changed", "unchanged")
            },
            "Omitted details": item["engine_omitted_findings"] + item["history_omitted_findings"],
        }
        for label, item in comparisons
    ], hide_index=True)
    with st.expander("Saved schemas, settings and masked evidence"):
        st.caption("Record keys and before/after values have been omitted from retained findings.")
        st.json({"checkpoints": result["checkpoints"], "comparisons": dict(comparisons)}, expanded=False)
