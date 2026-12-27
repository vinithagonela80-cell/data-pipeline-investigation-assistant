"""Local Streamlit entry point for checkpoint investigations."""

from dataclasses import asdict, replace
from hashlib import sha256
from io import BytesIO
from json import dumps
from pathlib import Path

import streamlit as st

from pipeline_investigation import history
from pipeline_investigation.guidance import CONTEXT_LIMITATION, MAX_CONTEXT_CHARS, code_indicators, for_investigation
from pipeline_investigation.guidance_ui import show_guidance
from pipeline_investigation.history_ui import STORAGE_ERRORS, STORAGE_FAILURE, choose_case, show_history
from pipeline_investigation.investigation import (
    CheckpointInput,
    ComparisonSettings,
    InvestigationLimits,
    InvestigationValidationError,
    OUTCOME_LABELS,
    investigate,
)
from pipeline_investigation.models import ComparisonStatus


LIMITS = InvestigationLimits()
SAMPLE_DIR = Path(__file__).resolve().parent / "sample_data"
DEMO = (
    ("Orders Source", "orders_source.csv"),
    ("After Join", "orders_after_join.csv"),
    ("After Transformation", "orders_after_transformation.csv"),
    ("Final Output", "orders_final.csv"),
)
STATUS_LABELS = {
    ComparisonStatus.COMPLETED: "Completed",
    ComparisonStatus.INCOMPLETE: "Incomplete coverage",
    ComparisonStatus.PRESENCE_ONLY: "Key presence only",
    ComparisonStatus.BLOCKED: "Blocked",
    ComparisonStatus.AWAITING_CONFIRMATION: "Awaiting schema confirmation",
}


def reset():
    st.session_state["reset_generation"] = st.session_state.get("reset_generation", 0) + 1
    for key in list(st.session_state):
        if key.startswith("ui_"):
            del st.session_state[key]


def clear_run():
    for key in ("ui_signature", "ui_approvals", "ui_pending_schema", "ui_requested_run",
                "ui_result", "ui_saved_run", "ui_save_failed", "ui_deleted_live_run"):
        st.session_state.pop(key, None)


def run_engine(checkpoints, keys=(), transitions=None, endpoint=None):
    return investigate(
        [CheckpointInput(name, BytesIO(data)) for name, data, _ in checkpoints],
        key_columns=keys, transition_settings=transitions, source_to_final_settings=endpoint,
        limits=LIMITS,
    )


def preserve_retained_checkpoint_order(previous_count):
    count = st.session_state["ui_count"]
    if count >= previous_count:
        return
    keys = [f"ui_position_{slot}" for slot in range(count)]
    positions = [st.session_state[key] for key in keys]
    # Compact the retained ranks before the widgets apply their new bounds.
    # Equal positions stay equal so the existing validation can ask for a decision.
    ranks = {position: rank for rank, position in enumerate(sorted(set(positions)), start=1)}
    for key, position in zip(keys, positions, strict=True):
        st.session_state[key] = ranks[position]


def collect_uploads(attempted):
    count = st.number_input(
        "Number of checkpoints", min_value=2, max_value=LIMITS.max_checkpoints, key="ui_count",
        on_change=preserve_retained_checkpoint_order, args=(st.session_state.get("ui_count", 2),),
    )
    st.caption(
        "Assign each checkpoint a unique position. Reducing the count removes the last upload slots "
        "and preserves the relative order of the retained checkpoints."
    )
    slots = []
    generation = st.session_state.get("reset_generation", 0)
    for slot in range(count):
        with st.container(border=True):
            st.markdown(f"**Upload slot {slot + 1}**")
            label, order = st.columns([3, 1])
            name = label.text_input(
                "Checkpoint name", value=f"Checkpoint {slot + 1}", key=f"ui_name_{slot}"
            )
            position = order.number_input(
                "Position", min_value=1, max_value=count, value=slot + 1, key=f"ui_position_{slot}"
            )
            upload = st.file_uploader("CSV file", type="csv", key=f"ui_upload_{generation}_{slot}")
            slots.append((position, name, upload))
            if upload is not None:
                attempted.append((position, name, upload.size, upload.file_id))

    if len({position for position, _, _ in slots}) != count:
        raise InvestigationValidationError("Assign a distinct position to every checkpoint.")
    if any(upload is None for _, _, upload in slots):
        return None
    if any(upload.size > LIMITS.csv.max_bytes for _, _, upload in slots):
        raise InvestigationValidationError("Each checkpoint must be at most 5 MiB.")
    if sum(upload.size for _, _, upload in slots) > LIMITS.max_total_bytes:
        raise InvestigationValidationError("All checkpoints together must be at most 20 MiB.")
    return tuple((name, upload.getvalue(), upload.file_id) for _, name, upload in sorted(slots))


def setup_pair(summaries, first, last, default_keys, namespace, label):
    earlier, later = summaries[first - 1], summaries[last - 1]
    key = f"ui_pair_{namespace}_{first}_{last}"
    missing_keys = tuple(column for column in default_keys if column not in earlier.columns)
    with st.expander(label):
        st.text(f"{earlier.name} → {later.name}")
        selected = st.multiselect(
            "Business key in the earlier checkpoint",
            earlier.columns,
            default=list(default_keys) if not missing_keys else [],
            key=f"{key}_keys_{default_keys!r}",
            help="Select columns in key order. Map a key column below if it was renamed.",
        )
        if missing_keys:
            st.text(f"Default key fields missing here: {column_list(missing_keys)}")
            st.caption("Choose a full key for this transition or leave it blocked.")
        mapping = {}
        if st.checkbox("Map renamed columns manually", key=f"{key}_mapping"):
            for index, name in enumerate(earlier.columns):
                st.text(f"Earlier column: {name}")
                target = st.selectbox(
                    "Later column", (None, *later.columns),
                    format_func=lambda value: "Use exact-name match when available" if value is None else value,
                    key=f"{key}_column_{index}",
                )
                if target is not None:
                    mapping[name] = target
    return ComparisonSettings(default_keys if missing_keys and not selected else tuple(selected), mapping)


def request_action(key, signature):
    st.session_state[key] = signature


def approve(signature, pair):
    if st.session_state.get("ui_signature") == signature:
        st.session_state["ui_approvals"].add(pair)
        st.session_state["ui_pending_schema"] = pair


def exact_text(value):
    """Render CSV text without conflating literal text, an empty field, or no value."""
    if value is None:
        return "Not applicable"
    if value == "":
        return "Empty value"
    quoted = dumps(value, ensure_ascii=False)
    return "".join(char if char.isprintable() else dumps(char)[1:-1] for char in quoted)


def column_list(columns):
    return ", ".join(map(exact_text, columns)) if columns else "None"


def show_field_pairs(label, columns):
    if columns:
        st.text(label)
        st.dataframe([
            {"Earlier column": exact_text(earlier), "Later column": exact_text(later)}
            for earlier, later in columns
        ], hide_index=True)


def key_cells(columns, key):
    return {
        f"Key {index}: {exact_text(column)}": exact_text(value)
        for index, (column, value) in enumerate(zip(columns, key, strict=True), start=1)
    }


def display_pair(transition, signature, *, endpoint=False, shared_endpoint=False):
    result = transition.comparison
    pair = (transition.before_position, transition.after_position)
    st.text(f"{result.before.name} → {result.after.name}  |  {STATUS_LABELS[result.status]}")
    if result.added_columns or result.removed_columns:
        st.text(f"Added columns: {column_list(result.added_columns)}")
        st.text(f"Removed columns: {column_list(result.removed_columns)}")
    if result.unmatched_before or result.unmatched_after:
        st.text(f"Unmatched earlier fields: {column_list(result.unmatched_before)}")
        st.text(f"Unmatched later fields: {column_list(result.unmatched_after)}")
    if result.issues:
        for issue in result.issues:
            st.text(issue)

    for label, keys in (("Earlier", result.before_keys), ("Later", result.after_keys)):
        if keys is not None and (keys.blank_row_count or keys.duplicate_key_count):
            st.text(
                f"{label}: {keys.blank_row_count} blank key rows, "
                f"{keys.duplicate_key_count} distinct duplicate keys."
            )
            if keys.blank_row_examples:
                rows = ", ".join(map(str, keys.blank_row_examples))
                st.text(f"Blank key row examples (data rows): {rows}")
            if keys.duplicate_key_examples:
                st.text(f"{label} duplicate key examples")
                st.dataframe([key_cells(keys.columns, key) for key in keys.duplicate_key_examples], hide_index=True)

    if result.status == ComparisonStatus.AWAITING_CONFIRMATION:
        show_field_pairs("Business key fields, in key order", zip(result.before_keys.columns, result.after_keys.columns, strict=True))
        show_field_pairs("Comparable value fields", result.comparable_columns)
        if not result.comparable_columns:
            st.text("No comparable value fields. Approval compares key presence only.")
        if not shared_endpoint:
            st.warning("Confirm these fields or return to setup and change the inputs.")
            st.button(
                "Approve this comparison", key=f"ui_approve_{pair}_{endpoint}",
                on_click=approve, args=(signature, pair),
            )
    if result.counts is not None:
        counts = result.counts
        for column, label, value in zip(
            st.columns(4), ("Missing", "Additional", "Changed", "Unchanged"),
            (counts.missing, counts.additional, counts.changed, counts.unchanged), strict=True,
        ):
            column.metric(label, value if value is not None else "Unavailable")
    show_field_pairs("Affected fields", result.affected_columns)
    if result.findings:
        st.dataframe([
            {
                "Finding": detail.kind.value,
                **key_cells(result.before_keys.columns, detail.key),
                "Earlier column": exact_text(detail.columns[0] if detail.columns else None),
                "Later column": exact_text(detail.columns[1] if detail.columns else None),
                "Before": exact_text(detail.before),
                "After": exact_text(detail.after),
            }
            for detail in result.findings
        ], hide_index=True)
    if result.omitted_findings:
        st.warning(f"{result.omitted_findings:,} details omitted. Counts are exact for the compared fields.")


def show_code_context(summaries, signature, approvals):
    st.subheader("Optional SQL or PySpark context")
    st.caption("Snippets stay in this session. Use synthetic or non-sensitive code and omit credentials.")
    st.caption("Changing the language or approving a transition's schema clears that transition's snippet.")
    st.caption(CONTEXT_LIMITATION)
    namespace = sha256(repr(signature).encode()).hexdigest()
    for index, (earlier, later) in enumerate(zip(summaries, summaries[1:]), start=1):
        with st.expander(f"Code context for transition {index}"):
            st.text(f"{earlier.name} → {later.name}")
            language = st.selectbox("Language", ("SQL", "PySpark"), key=f"ui_language_{namespace}_{index}")
            schema_approved = (index, index + 1) in approvals
            snippet = st.text_area(
                "Optional snippet", max_chars=MAX_CONTEXT_CHARS,
                key=f"ui_context_{namespace}_{index}_{language}_{schema_approved}",
            )
            if snippet:
                try:
                    indicators = code_indicators(language, snippet)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.text("Text indicators: " + (", ".join(indicators) if indicators else "none recognized"))


def show_result(result, signature):
    st.header("3. Investigation results")
    st.text(f"Investigation outcome: {OUTCOME_LABELS[result.outcome]}")
    if result.first_structural_divergence is None:
        st.text("Structural divergence: none observed.")
    else:
        index = result.first_structural_divergence.transition_number
        pair = result.transitions[index - 1].comparison
        st.text(f"First structural divergence: transition {index}, {pair.before.name} → {pair.after.name}.")
    st.text(result.record_summary)
    if result.unresolved_record_transitions:
        st.warning(
            "Record coverage gaps at adjacent transitions "
            + ", ".join(map(str, result.unresolved_record_transitions))
            + "."
        )
    st.caption("Quoted text preserves whitespace and leading zeros. Empty value and Not applicable are separate labels.")
    st.caption("Differences are observations. An engineer determines whether they are expected.")
    show_guidance([asdict(item) for item in for_investigation(result)], [item.name for item in result.checkpoints])
    for index, transition in enumerate(result.transitions, start=1):
        with st.expander(f"Transition {index}", expanded=True):
            display_pair(transition, signature)
    with st.expander("Source-to-final summary", expanded=True):
        st.caption("This endpoint comparison is separate from the adjacent sequence.")
        display_pair(result.source_to_final, signature, endpoint=True, shared_endpoint=len(result.transitions) == 1)


def main():
    st.set_page_config(page_title="Data Pipeline Debugging & Investigation Assistant", layout="wide")
    st.title("Data Pipeline Debugging & Investigation Assistant")
    st.caption("Local workspace · Compare ordered CSV checkpoints and inspect the first observed difference.")
    store = history.HistoryStore(history.default_db_path())
    try:
        store.initialize()
        case = choose_case(store)
    except STORAGE_ERRORS:
        st.error(STORAGE_FAILURE)
        case = None

    investigation_tab, history_tab = st.tabs(("Investigation", "History and case details"))
    with investigation_tab:
        show_investigation(store, case)
    with history_tab:
        try:
            show_history(store, case)
        except STORAGE_ERRORS:
            st.session_state.pop("ui_prepared_export", None)
            st.error("Saved history could not be loaded.")


def show_investigation(store, case):
    if case:
        st.text(f"Active case: {case.name}")
    else:
        st.info("Create or select a case before saving an investigation.")
    st.button("Reset investigation", on_click=reset, key="reset")
    st.header("1. Checkpoints")
    mode = st.radio("Input mode", ("Upload CSVs", "Synthetic demo"), horizontal=True, key="ui_mode")
    attempted = []
    fingerprint = None
    blocked_request = st.session_state.pop("ui_blocked_request", None)
    try:
        checkpoints = (
            tuple((name, (SAMPLE_DIR / file).read_bytes(), file) for name, file in DEMO)
            if mode == "Synthetic demo" else collect_uploads(attempted)
        )
        if mode == "Synthetic demo":
            attempted = [
                (position, name, len(data), file_id)
                for position, (name, data, file_id) in enumerate(checkpoints, start=1)
            ]
        if checkpoints is None:
            clear_run()
            st.info("Upload one CSV per checkpoint to inspect schemas and select keys.")
            return
        fingerprint = (
            mode, tuple((name, file_id, sha256(data).hexdigest()) for name, data, file_id in checkpoints)
        )
        if st.session_state.get("ui_preview_signature") != fingerprint:
            clear_run()
            st.session_state.pop("ui_preview_signature", None)
            st.session_state.pop("ui_previews", None)
            st.session_state["ui_previews"] = run_engine(checkpoints).checkpoints
            st.session_state["ui_preview_signature"] = fingerprint
        summaries = st.session_state["ui_previews"]
    except InvestigationValidationError as exc:
        clear_run()
        st.error("Check the checkpoint inputs.")
        st.text(str(exc))
        if case:
            blocked_signature = (case.id, mode, fingerprint, tuple(attempted), str(exc))
            st.button(
                "Record blocked attempt", key="ui_record_blocked", on_click=request_action,
                args=("ui_blocked_request", blocked_signature),
            )
        if case and blocked_request == blocked_signature:
            try:
                metadata = [(position, name, size) for position, name, size, _ in sorted(attempted)]
                store.save_blocked_input(case.id, str(exc), metadata)
            except STORAGE_ERRORS:
                st.error("Blocked attempt could not be saved.")
            else:
                st.success("Blocked attempt saved.")
        return

    st.dataframe([
        {
            "Position": index, "Checkpoint": summary.name, "Rows": summary.row_count,
            "Columns": len(summary.columns), "Empty fields": sum(summary.null_counts.values()),
        }
        for index, summary in enumerate(summaries, start=1)
    ], hide_index=True)
    with st.expander("Checkpoint columns and empty-field counts"):
        st.dataframe([
            {"Checkpoint": summary.name, "Column": column, "Empty values": count}
            for summary in summaries for column, count in summary.null_counts.items()
        ], hide_index=True)

    st.header("2. Business keys and mappings")
    st.caption("Keys match as exact text, including leading zeros. Formatting differences count as changes.")
    namespace = sha256(repr(fingerprint).encode()).hexdigest()
    keys = tuple(st.multiselect(
        "Default business key", summaries[0].columns,
        default=["order_id"] if mode == "Synthetic demo" and "order_id" in summaries[0].columns else [],
        key=f"ui_keys_{namespace}",
        help="Select one or more columns in key order. Use the panels below for pair-specific keys or mappings.",
    ))
    last = len(summaries)
    settings = {
        (position, position + 1): setup_pair(
            summaries, position, position + 1, keys, namespace, f"Transition {position} settings"
        )
        for position in range(1, last)
    }
    if last > 2:
        settings[(1, last)] = setup_pair(summaries, 1, last, keys, namespace, "Source-to-final settings")
    signature = (
        case.id if case else None, fingerprint, keys,
        tuple((pair, item.key_columns, tuple(item.column_mapping.items())) for pair, item in settings.items()),
    )
    if st.session_state.get("ui_signature") != signature:
        clear_run()
        st.session_state["ui_signature"] = signature
        st.session_state["ui_approvals"] = set()

    show_code_context(summaries, signature, st.session_state["ui_approvals"])

    if not keys or any(not item.key_columns for item in settings.values()):
        st.info("Select a business key for the investigation and for any pair that needs different columns.")
    ready = case is not None and bool(keys) and all(item.key_columns for item in settings.values())
    approved_pair = st.session_state.pop("ui_pending_schema", None)
    run_request = st.session_state.pop("ui_requested_run", None)
    st.button(
        "Run investigation", type="primary", disabled=not ready, key="ui_submit",
        on_click=request_action, args=("ui_requested_run", signature),
    )
    if ready and (run_request == signature or approved_pair is not None):
        approvals = st.session_state["ui_approvals"]
        approved_settings = {
            pair: replace(item, confirm_schema=pair in approvals) for pair, item in settings.items()
        }
        transitions = {
            (summaries[first - 1].name, summaries[end - 1].name): approved_settings[(first, end)]
            for first, end in settings if end == first + 1
        }
        result = run_engine(
            checkpoints, keys, transitions, approved_settings.get((1, last)) if last > 2 else None,
        )
        st.session_state["ui_result"] = result
        st.session_state.pop("ui_saved_run", None)
        st.session_state.pop("ui_save_failed", None)
        st.session_state.pop("ui_deleted_live_run", None)
        try:
            st.session_state["ui_saved_run"] = store.save_run(case.id, result, approved_pair=approved_pair)
        except STORAGE_ERRORS:
            if approved_pair is not None:
                approvals.discard(approved_pair)
            st.session_state["ui_save_failed"] = True
    saved_run_id = st.session_state.get("ui_saved_run")
    if case is not None and saved_run_id:
        try:
            exists = store.run_exists(case.id, saved_run_id)
        except STORAGE_ERRORS:
            st.warning("Local history is unavailable. The saved run status could not be verified.")
        else:
            if exists:
                st.success("Run saved to the active case.")
                st.caption("Open History and case details and select this saved run to download its PDF or CSV.")
            else:
                st.session_state.pop("ui_saved_run", None)
                st.session_state["ui_deleted_live_run"] = True
    if st.session_state.get("ui_deleted_live_run"):
        st.info("The result is still available in this session. Its saved run was deleted.")
    if st.session_state.get("ui_save_failed"):
        st.error("Comparison finished, but its run was not saved to local history.")
    if "ui_result" in st.session_state:
        show_result(st.session_state["ui_result"], signature)


if __name__ == "__main__":
    main()
