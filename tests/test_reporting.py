from contextlib import closing
import csv
from dataclasses import replace
from datetime import UTC, datetime
from io import BytesIO, StringIO
import re
import sqlite3

import pytest

from pipeline_investigation import reporting
from pipeline_investigation.comparison import PairLimits
from pipeline_investigation.history import HistoryStore
from pipeline_investigation.investigation import CheckpointInput, ComparisonSettings, InvestigationLimits, investigate


@pytest.fixture
def local_case(tmp_path):
    store = HistoryStore(tmp_path / "history.sqlite3")
    store.initialize()
    return store, store.create_case("Synthetic orders")


def save(local_case, before, after, *, settings=None, limits=InvestigationLimits()):
    store, case_id = local_case
    pairs = {("Earlier", "Later"): settings} if settings is not None else None
    result = investigate(
        (CheckpointInput("Earlier", BytesIO(before)), CheckpointInput("Later", BytesIO(after))),
        key_columns=("id",), transition_settings=pairs, limits=limits,
    )
    return store.get_run(case_id, store.save_run(case_id, result))


def csv_rows(case, run):
    return list(csv.DictReader(StringIO(reporting.generate_csv(case, run).decode("utf-8-sig"), newline="")))


@pytest.fixture
def paragraph_text(monkeypatch):
    captured = []
    real_paragraph = reporting._paragraph

    def collect(value, style):
        captured.append(value)
        return real_paragraph(value, style)

    monkeypatch.setattr(reporting, "_paragraph", collect)
    return captured


def test_pdf_uses_saved_identity_utc_timestamp_and_current_case_details(local_case, paragraph_text):
    store, case_id = local_case
    run = save(local_case, b"id,value\n0001,A\n0002,B\n", b"id,value\n0001,C\n0003,D\n")
    store.update_case(case_id, "Resolved", "Confirmed synthetic change", "Updated review guide")
    case = store.get_case(case_id)
    generated = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    payload = reporting.generate_pdf(case, run, generated_at=generated)
    assert payload.startswith(b"%PDF-") and payload.rstrip().endswith(b"%%EOF")
    assert int(re.search(rb"startxref\s+(\d+)", payload).group(1)) < len(payload)
    assert reporting.TITLE in paragraph_text
    assert f"Case ID: {case_id}" in paragraph_text
    assert f"Saved run ID: {run.id}" in paragraph_text
    assert f"Saved run timestamp (UTC): {run.created_at}" in paragraph_text
    assert "Report generated (UTC): 2030-01-02T03:04:05.000000+00:00" in paragraph_text
    assert "Current case details" in paragraph_text and "Status: Resolved" in paragraph_text
    assert "Resolution notes: Confirmed synthetic change" in paragraph_text
    assert "Corrective action: Updated review guide" in paragraph_text
    assert "Recorded counts: Missing 1, Additional 1, Changed 1, Unchanged 0" in paragraph_text
    assert "First structural divergence: None observed" in paragraph_text
    assert "First record-level divergence: Transition 1, Earlier to Later" in paragraph_text
    assert "Source-to-final summary: Earlier to Later" in paragraph_text
    assert any(text.startswith("Possible explanation:") for text in paragraph_text)


@pytest.mark.parametrize(
    ("later", "settings", "outcome", "calculated"),
    [
        (b"id,amount,added\n1,B,X\n", ComparisonSettings(("id",), confirm_schema=True), "Incomplete coverage", True),
        (b"id,other\n1,B\n", ComparisonSettings(("id",), confirm_schema=True), "Key presence only", False),
        (b"id,amount,added\n1,B,X\n", None, "Awaiting schema confirmation", False),
        (b"id,amount\n1,B\n1,C\n", None, "Blocked", False),
    ],
)
def test_limited_coverage_keeps_unavailable_counts_distinct(local_case, paragraph_text, later, settings, outcome, calculated):
    store, case_id = local_case
    run = save(local_case, b"id,amount\n1,A\n", later, settings=settings)
    case = store.get_case(case_id)
    assert reporting.generate_pdf(case, run).startswith(b"%PDF-")
    assert "Coverage: " + outcome in paragraph_text
    row = csv_rows(case, run)[0]
    assert row["coverage"] == outcome
    assert row["changed"] == ("1" if calculated else "Not calculated")
    if outcome == "Key presence only":
        assert row["missing"] == "0"
    if outcome == "Incomplete coverage":
        assert "Schema decision: Approved for this comparison" in paragraph_text
        assert 'Added fields: "added"' in paragraph_text
        assert "First structural divergence: Transition 1, Earlier to Later" in paragraph_text


def test_blocked_before_comparison_and_legacy_runs_are_exportable(local_case, paragraph_text):
    store, case_id = local_case
    case = store.get_case(case_id)
    blocked_id = store.save_blocked_input(case_id, "Invalid CSV", [(2, "Later", 12)])
    blocked = store.get_run(case_id, blocked_id)
    reporting.generate_pdf(case, blocked)
    assert "Blocked before comparison: Invalid CSV" in paragraph_text
    assert "Record-level divergence: Not calculated" in paragraph_text
    [row] = csv_rows(case, blocked)
    assert row["row_type"] == "validation" and row["missing"] == "Not calculated"
    run = save(local_case, b"id,v\n1,A\n", b"id,v\n1,B\n")
    legacy = replace(run, result={key: value for key, value in run.result.items() if key != "guidance"})
    reporting.generate_pdf(case, legacy)
    assert "Guidance was not retained for this earlier run." in paragraph_text
    assert csv_rows(case, legacy)[0]["changed"] == "1"


@pytest.mark.parametrize("earlier_snapshot", [False, True])
def test_partial_endpoint_coverage_exports_preserve_saved_evidence(local_case, paragraph_text, earlier_snapshot):
    store, case_id = local_case
    result = investigate(
        (
            CheckpointInput("Source", BytesIO(b"id,v\n0001,A\n0002,B\n")),
            CheckpointInput("Middle", BytesIO(b"id,v\n0001,A\n0001,B\n")),
            CheckpointInput("Final", BytesIO(b"id,v\n0001,C\n0002,B\n")),
        ),
        key_columns=("id",),
    )
    run_id = store.save_run(case_id, result)
    with closing(sqlite3.connect(store.path)) as db:
        if earlier_snapshot:
            with db:
                db.execute(
                    "UPDATE runs SET status = 'blocked', "
                    "result_json = json_set(result_json, '$.record_summary', ?) WHERE id = ?",
                    ("No record-level comparisons could be made. Differences cannot be ruled out.", run_id),
                )
        original = db.execute("SELECT status, result_json FROM runs WHERE id = ?", (run_id,)).fetchone()
        run = store.get_run(case_id, run_id)
        case = store.get_case(case_id)
        assert store.list_runs(case_id)[0].status == run.status == "incomplete"
        assert reporting.generate_pdf(case, run).startswith(b"%PDF-")
        assert "Saved run outcome: Partial coverage" in paragraph_text
        assert "First record-level divergence: Cannot be localized from adjacent comparisons" in paragraph_text
        assert "Recorded counts: Missing 0, Additional 0, Changed 1, Unchanged 1" in paragraph_text
        assert not any("No record-level comparisons could be made" in line for line in paragraph_text)
        rows = [row for row in csv_rows(case, run) if row["row_type"] == "comparison_summary"]
        assert [row["run_outcome"] for row in rows] == ["Partial coverage"] * 3
        assert [(row["comparison_id"], row["coverage"], row["changed"], row["unchanged"]) for row in rows] == [
            ("transition_1", "Blocked", "Not calculated", "Not calculated"),
            ("transition_2", "Blocked", "Not calculated", "Not calculated"),
            ("source_to_final", "Completed", "1", "1"),
        ]
        assert db.execute("SELECT status, result_json FROM runs WHERE id = ?", (run_id,)).fetchone() == original


def test_csv_round_trip_formula_fields_and_missing_raw_evidence(local_case, paragraph_text):
    store, case_id = local_case
    def payload(fields, values):
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(fields)
        writer.writerows(values)
        return output.getvalue().encode()

    columns = ("id", ' =1 + 1, "quoted"\nline', "0007")
    run = save(
        local_case, payload(columns, [("SYNTHETIC_PRIVATE_KEY", "RAW_BEFORE", "A"), ("OTHER_KEY", "x", "x")]),
        payload(columns, [("SYNTHETIC_PRIVATE_KEY", "", "B")]),
    )
    case = store.get_case(case_id)
    rows = csv_rows(case, run)
    findings = [row for row in rows if row["comparison_id"] == "transition_1" and row["row_type"] == "finding"]
    missing, changed, numeric = findings
    assert missing["record_key_status"] == "Not retained"
    assert missing["before_value_status"] == "Not applicable"
    assert changed["earlier_field"] == '\' =1 + 1, "quoted"\nline'
    assert changed["before_value_status"] == changed["after_value_status"] == "Not retained"
    assert numeric["earlier_field"] == "0007"
    for marker in ("SYNTHETIC_PRIVATE_KEY", "RAW_BEFORE", "OTHER_KEY"):
        assert marker not in reporting.generate_csv(case, run).decode("utf-8-sig")
    reporting.generate_pdf(case, run)
    assert not any("SYNTHETIC_PRIVATE_KEY" in text or "RAW_BEFORE" in text for text in paragraph_text)


@pytest.mark.parametrize(
    "value",
    ["=1+1", " +1", "-1", "@name", "\ttext", "\r\ntext", "\ufeff＝1", "＠test",
     "\x00=1", " \x01@name", "\u200b \x7f+1", "\u200e\u00a0-1"],
)
def test_csv_neutralizes_formula_starters(value):
    assert reporting.spreadsheet_text(value) == "'" + value


def test_blocked_checkpoint_name_with_line_breaks_fits_pdf(local_case, paragraph_text):
    store, case_id = local_case
    run_id = store.save_blocked_input(
        case_id, "Checkpoint names must be printable.",
        [(1, "x\n" * 110, 12), (2, "Later", 24)],
    )
    run = store.get_run(case_id, run_id)
    case = store.get_case(case_id)
    pdf = reporting.generate_pdf(case, run)
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    assert len(re.findall(rb"/Type /Page\b", pdf)) <= 2
    assert r"x\n" * 110 in paragraph_text
    assert "Later" in paragraph_text
    assert "Blocked before comparison: Checkpoint names must be printable." in paragraph_text


def test_long_unicode_and_markup_labels_render_across_pages(local_case, paragraph_text):
    store, case_id = local_case
    store.update_case(case_id, "Open", ("Café <b> & 漢字\n" * 130), "X" * 2000)
    label = ("long_field_" + "X" * 228).encode()
    header = b"id," + label + b"\n"
    run = save(local_case, header + b"01,A\n", header + b"01,B\n")
    pdf = reporting.generate_pdf(store.get_case(case_id), run)
    assert pdf.startswith(b"%PDF-") and len(re.findall(rb"/Type /Page\b", pdf)) >= 2
    assert any("Café <b> & 漢字" in text for text in paragraph_text)
    assert b"/URI" not in pdf and b"/JavaScript" not in pdf


def test_omissions_and_cross_case_selection_are_enforced(local_case, paragraph_text, monkeypatch):
    store, case_id = local_case
    before = b"id,v\n" + b"".join(f"{i},A\n".encode() for i in range(110))
    after = b"id,v\n" + b"".join(f"{i},B\n".encode() for i in range(110))
    run = save(local_case, before, after, limits=InvestigationLimits(pair=PairLimits(max_findings=105)))
    case = store.get_case(case_id)
    rows = [row for row in csv_rows(case, run) if row["comparison_id"] == "transition_1"]
    summary, *findings = rows
    assert (summary["changed"], summary["engine_omitted_findings"], summary["history_omitted_findings"]) == ("110", "5", "5")
    assert len(findings) == 100
    reporting.generate_pdf(case, run)
    assert "Omitted finding details: 5 by the comparison engine, 5 by saved-history limits" in paragraph_text
    another = store.get_case(store.create_case("Other synthetic case"))
    for exporter in (reporting.generate_pdf, reporting.generate_csv):
        with pytest.raises(reporting.ExportError, match="does not belong"):
            exporter(another, run)
    assert all(re.fullmatch(r"[A-Za-z0-9_-]+\.(pdf|csv)", filename)
               for filename in reporting.download_names(r"../\Unsafe\Case"))
    monkeypatch.setattr(reporting, "MAX_EXPORT_BYTES", 1)
    for exporter in (reporting.generate_pdf, reporting.generate_csv):
        with pytest.raises(reporting.ExportError, match="file limit"):
            exporter(case, run)


def test_export_size_boundary():
    maximum = b"x" * (2 * 1024 * 1024)
    assert reporting._bounded(maximum) == maximum
    with pytest.raises(reporting.ExportError, match="2 MiB"):
        reporting._bounded(maximum + b"x")


def test_exports_mask_sensitive_shapes_in_saved_notes_and_metadata(local_case, paragraph_text):
    store, case_id = local_case
    store.update_case(case_id, "Open", "Contact engineer@example.invalid", r"Check C:\Synthetic\private.csv")
    run_id = store.save_blocked_input(case_id, "Invalid label: token=synthetic-secret")
    run, case = store.get_run(case_id, run_id), store.get_case(case_id)
    reporting.generate_pdf(case, run)
    assert "Resolution notes: Contact [redacted]" in paragraph_text
    assert "Corrective action: Check [redacted]" in paragraph_text
    assert "Blocked before comparison: Invalid label: [redacted]" in paragraph_text
    [row] = csv_rows(case, run)
    assert "Invalid label: [redacted]" in row["note"]
    assert "synthetic-secret" not in row["note"]
