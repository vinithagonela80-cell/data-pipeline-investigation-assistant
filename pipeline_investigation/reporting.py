"""Privacy-safe, in-memory exports of saved investigations."""

import csv
from datetime import UTC, datetime
from io import BytesIO, StringIO
from pathlib import Path
import re
import unicodedata
from xml.sax.saxutils import escape

from reportlab import __file__ as reportlab_file
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from .history import RESULT_VERSION, Case, SavedRun, _safe_text, saved_record_summary
from .investigation import OUTCOME_LABELS, UNLOCALIZED_DIVERGENCE


TITLE = "Data Pipeline Debugging & Investigation Assistant"
MAX_EXPORT_BYTES = 2 * 1024 * 1024
NOT_CALCULATED = "Not calculated"
NOT_APPLICABLE = "Not applicable"
NOT_RETAINED = "Not retained"
_COUNT_FIELDS = ("missing", "additional", "changed", "unchanged")
_STATUS = {
    "completed": "Completed",
    "incomplete": "Incomplete coverage",
    "blocked": "Blocked",
    "awaiting_confirmation": "Awaiting schema confirmation",
    "presence_only": "Key presence only",
}
_PRIVACY = (
    "Masked export. Original CSVs, raw business keys, before/after values and SQL or PySpark snippets "
    "are excluded. Keep the downloaded file private."
)


class ExportError(ValueError):
    """The selected saved run cannot be exported."""


def download_names(run_id: str) -> tuple[str, str]:
    slug = re.sub(r"[^A-Za-z0-9_-]", "-", run_id)[:48].strip("-_") or "saved-run"
    return f"investigation-{slug}.pdf", f"investigation-{slug}-findings.csv"


def _check_selection(case: Case, run: SavedRun) -> None:
    if run.case_id != case.id:
        raise ExportError("The saved run does not belong to the selected case.")
    if run.result_version != RESULT_VERSION:
        raise ExportError("This saved result version cannot be exported.")


def _bounded(payload: bytes) -> bytes:
    if len(payload) > MAX_EXPORT_BYTES:
        raise ExportError("The export exceeds the 2 MiB file limit.")
    return payload


def _label(value, limit=256):
    text = _safe_text(value, limit)
    return "".join(
        f"\\u{ord(char):04x}" if unicodedata.category(char) == "Cc" and char not in "\t\r\n" else char
        for char in text
    )


def _count(value):
    return NOT_CALCULATED if value is None else str(value)


def _checkpoint_name(result, position):
    return _label(result["checkpoints"][position - 1]["name"])


def _comparisons(result):
    for index, pair in enumerate(result["transitions"], start=1):
        yield f"transition_{index}", f"Transition {index}", pair
    if result["source_to_final"] is not None:
        yield "source_to_final", "Source-to-final summary", result["source_to_final"]


_CSV_FIELDS = (
    "case_id", "run_id", "saved_run_utc", "result_version", "run_outcome",
    "comparison_id", "earlier_position", "earlier_checkpoint", "later_position", "later_checkpoint",
    "coverage", "row_type", "finding_type", "earlier_field", "later_field",
    "record_key_status", "before_value_status", "after_value_status",
    *_COUNT_FIELDS, "engine_omitted_findings", "history_omitted_findings", "note",
)


def spreadsheet_text(value: str) -> str:
    """Neutralize a risky spreadsheet formula prefix at the export boundary."""
    for char in value:
        category = unicodedata.category(char)
        if category == "Cc" or char in "=+-@＝＋－＠":
            return "'" + value
        if not char.isspace() and category != "Cf":
            break
    return value


def generate_csv(case: Case, run: SavedRun) -> bytes:
    """Export masked finding rows with exact counts and omission summaries."""
    _check_selection(case, run)
    result = run.result
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=_CSV_FIELDS, quoting=csv.QUOTE_ALL)
    writer.writeheader()
    identity = {
        "case_id": _label(case.id), "run_id": _label(run.id), "saved_run_utc": _label(run.created_at),
        "run_outcome": OUTCOME_LABELS[run.status], "result_version": str(run.result_version),
    }

    def write(row):
        writer.writerow({key: spreadsheet_text(str(value)) for key, value in (identity | row).items()})

    if "validation_issue" in result:
        write({
            "row_type": "validation", "coverage": "Blocked",
            **dict.fromkeys(_COUNT_FIELDS, NOT_CALCULATED),
            "note": _label(result["validation_issue"], 1024) + " " + _PRIVACY,
        })
    for comparison_id, _, pair in _comparisons(result):
        pair_identity = {
            "comparison_id": comparison_id,
            "earlier_position": str(pair["before_position"]),
            "earlier_checkpoint": _checkpoint_name(result, pair["before_position"]),
            "later_position": str(pair["after_position"]),
            "later_checkpoint": _checkpoint_name(result, pair["after_position"]),
            "coverage": _STATUS[pair["status"]],
        }
        write(pair_identity | {
            "row_type": "comparison_summary",
            **{key: _count((pair["counts"] or {}).get(key)) for key in _COUNT_FIELDS},
            "engine_omitted_findings": str(pair["engine_omitted_findings"]),
            "history_omitted_findings": str(pair["history_omitted_findings"]),
            "note": " ".join([*(_label(issue) for issue in pair["issues"]), _PRIVACY]),
        })
        for finding in pair["findings"]:
            fields = finding["columns"]
            changed = finding["kind"] == "changed"
            write(pair_identity | {
                "row_type": "finding",
                "finding_type": finding["kind"],
                "earlier_field": _label(fields[0]) if fields else NOT_APPLICABLE,
                "later_field": _label(fields[1]) if fields else NOT_APPLICABLE,
                "record_key_status": NOT_RETAINED,
                "before_value_status": NOT_RETAINED if changed else NOT_APPLICABLE,
                "after_value_status": NOT_RETAINED if changed else NOT_APPLICABLE,
            })
    return _bounded(stream.getvalue().encode("utf-8-sig"))


def _names(values):
    return ", ".join(f'"{_label(value)}"' for value in values) if values else "None recorded"


def _mapping(values):
    return ", ".join(f'"{_label(before)}" to "{_label(after)}"' for before, after in values) if values else "None recorded"


def _pair_label(result, pair):
    return " to ".join(
        _checkpoint_name(result, pair[key]) for key in ("before_position", "after_position")
    )


def _divergence(result, key):
    divergence = result[key]
    if divergence is None:
        return "None observed"
    number = divergence["transition_number"]
    return f"Transition {number}, {_pair_label(result, result['transitions'][number - 1])}"


def _schema_decision(pair):
    if pair["status"] == "awaiting_confirmation":
        return "Awaiting explicit approval"
    if pair["settings"]["confirm_schema"]:
        return "Approved for this comparison"
    return "No explicit approval recorded"


def _font_names():
    # ReportLab ships these fonts with the pinned dependency.
    directory = Path(reportlab_file).parent / "fonts"
    names = ("InvestigationSans", "InvestigationSansBold")
    for name, file in zip(names, ("Vera.ttf", "VeraBd.ttf"), strict=True):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(directory / file)))
    return names


def _paragraph(value, style):
    supported = pdfmetrics.getFont(style.fontName).face.charWidths
    value = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    safe = "".join(char if char == "\n" or ord(char) in supported else ascii(char)[1:-1] for char in value)
    return Paragraph(escape(safe).replace("\n", "<br/>"), style)


def generate_pdf(case: Case, run: SavedRun, *, generated_at: datetime | None = None) -> bytes:
    """Produce a report of immutable run evidence and current case details."""
    _check_selection(case, run)
    timestamp = generated_at if generated_at is not None else datetime.now(UTC)
    if timestamp.utcoffset() is None:
        raise ExportError("Report generation time must include a time zone.")
    generated = timestamp.astimezone(UTC).isoformat(timespec="microseconds")

    regular, bold = _font_names()
    ink = colors.HexColor("#172B31")
    accent = colors.HexColor("#176856")
    muted = colors.HexColor("#496067")
    body = ParagraphStyle("Body", fontName=regular, fontSize=9, leading=13, textColor=ink,
                          spaceAfter=4, allowWidows=0, allowOrphans=0, splitLongWords=True)
    title = ParagraphStyle("Title", parent=body, fontName=bold, fontSize=21, leading=25,
                           spaceAfter=8, keepWithNext=True)
    section = ParagraphStyle("Section", parent=body, fontName=bold, fontSize=13, leading=17,
                             textColor=accent, spaceBefore=12, spaceAfter=5, keepWithNext=True)
    subhead = ParagraphStyle("Subhead", parent=body, fontName=bold, fontSize=10, leading=14,
                             spaceBefore=7, keepWithNext=True)
    small = ParagraphStyle("Small", parent=body, fontSize=8, leading=11, textColor=muted)
    cell = ParagraphStyle("Cell", parent=body, spaceAfter=0)
    column_header = ParagraphStyle("ColumnHeader", parent=cell, fontName=bold)

    result = run.result
    story = [_paragraph(TITLE, title), _paragraph("Investigation report", small)]

    def line(label, value):
        story.append(_paragraph(f"{label}: {value}", body))

    story.append(_paragraph("Report and run identity", section))
    line("Case name", _label(case.name))
    line("Case ID", _label(case.id))
    line("Saved run ID", _label(run.id))
    line("Saved run timestamp (UTC)", _label(run.created_at))
    line("Report generated (UTC)", generated)
    line("Saved run outcome", OUTCOME_LABELS[run.status])
    line("Saved result version", str(run.result_version))

    story.append(_paragraph("Current case details", section))
    story.append(_paragraph(
        "Case details reflect the case at report generation time. Saved observations are historical.", small
    ))
    line("Status", _label(case.status))
    line("Last case update (UTC)", _label(case.updated_at))
    line("Resolution notes", _label(case.resolution_notes, 2000) or "None recorded")
    line("Corrective action", _label(case.corrective_action, 2000) or "None recorded")

    story.append(_paragraph("Ordered checkpoints", section))
    if result["checkpoints"]:
        rows = [[_paragraph(label, column_header) for label in ("Position", "Checkpoint name", "Rows", "Bytes")]]
        for index, checkpoint in enumerate(result["checkpoints"], start=1):
            # A blocked attempt can retain an invalid label with embedded line breaks.
            name = _label(checkpoint["name"]).translate({9: "\\t", 10: "\\n", 13: "\\r"})
            rows.append([_paragraph(value, cell) for value in (
                str(checkpoint.get("position", index)), name,
                _count(checkpoint.get("row_count")), str(checkpoint["byte_count"]),
            )])
        table = LongTable(rows, colWidths=(58, 265, 88, 89), repeatRows=1, splitInRow=1, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8F3EF")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F7F7")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(table)
    else:
        story.append(_paragraph("No checkpoint metadata was retained.", body))

    story.append(_paragraph("Saved divergence and coverage", section))
    if "validation_issue" in result:
        line("Blocked before comparison", _label(result["validation_issue"], 1024))
        line("Structural divergence", NOT_CALCULATED)
        line("Record-level divergence", NOT_CALCULATED)
        story.append(_paragraph("Adjacent and source-to-final counts were not calculated.", body))
    else:
        line("First structural divergence", _divergence(result, "first_structural_divergence"))
        record_divergence = _divergence(result, "first_record_divergence")
        if result["first_record_divergence"] is None:
            if all(pair["counts"] is None for pair in result["transitions"]):
                record_divergence = UNLOCALIZED_DIVERGENCE
            elif result["unresolved_record_transitions"]:
                record_divergence = "None observed within available coverage"
        line("First record-level divergence", record_divergence)
        line("Adjacent record coverage", _label(saved_record_summary(result), 1024))
        gaps = result["unresolved_record_transitions"]
        if gaps:
            line("Adjacent transitions with coverage gaps", ", ".join(map(str, gaps)))

    for comparison_id, label, pair in _comparisons(result):
        pair_start = len(story)
        if comparison_id == "transition_1":
            story.append(_paragraph("Adjacent comparisons", section))
        heading = f"{label}: {_pair_label(result, pair)}"
        story.append(_paragraph(heading, section if comparison_id == "source_to_final" else subhead))
        line("Coverage", _STATUS[pair["status"]])
        line("Recorded counts", ", ".join(
            f"{key.title()} {_count((pair['counts'] or {}).get(key))}" for key in _COUNT_FIELDS
        ))
        line("Selected key fields (earlier)", _names(pair["settings"]["key_columns"]))
        if pair["after_keys"] is not None:
            line("Mapped key fields (later)", _names(pair["after_keys"]["columns"]))
        line("Explicit column mappings", _mapping(pair["settings"]["column_mapping"]))
        line("Schema decision", _schema_decision(pair))
        schema = pair["schema"]
        for field, heading_text in (("added_columns", "Added fields"), ("removed_columns", "Removed fields"),
                                    ("unmatched_before", "Unmatched earlier fields"), ("unmatched_after", "Unmatched later fields")):
            if schema[field]:
                line(heading_text, _names(schema[field]))
        line("Affected field pairs", _mapping(pair["affected_columns"]))
        for side, key in (("Earlier", "before_keys"), ("Later", "after_keys")):
            validation = pair[key]
            if validation is not None:
                line(f"{side} key validation", (
                    f"blank rows {_count(validation['blank_row_count'])}, "
                    f"duplicate keys {_count(validation['duplicate_key_count'])}, "
                    f"unavailable fields {_names(validation['missing_columns'])}"
                ))
        for issue in pair["issues"]:
            line("Comparison note", _label(issue))
        line("Omitted finding details", (
            f"{pair['engine_omitted_findings']} by the comparison engine, "
            f"{pair['history_omitted_findings']} by saved-history limits"
        ))
        story[pair_start:] = [KeepTogether(story[pair_start:])]

    story.append(_paragraph("Evidence-based investigation guidance", section))
    if "guidance" not in result:
        note = ("No transition guidance was available for this blocked input attempt."
                if "validation_issue" in result else "Guidance was not retained for this earlier run.")
        story.append(_paragraph(note, body))
    elif not any(item["suggestions"] for item in result["guidance"]):
        story.append(_paragraph("No guidance was triggered for the compared transitions.", body))
    else:
        for item in result["guidance"]:
            if not item["suggestions"]:
                continue
            story.append(_paragraph(f"Transition {item['before_position']}: {_pair_label(result, item)}", subhead))
            for suggestion in item["suggestions"]:
                line("Observed evidence", _label(suggestion["evidence"]))
                if suggestion["possible_explanation"]:
                    line("Possible explanation", _label(suggestion["possible_explanation"]))
                line("Recommended check", _label(suggestion["next_step"]))
                if suggestion["limitation"]:
                    line("Limitation", _label(suggestion["limitation"], 512))
                story.append(Spacer(1, 4))

    story.append(_paragraph("Privacy and interpretation", section))
    story.append(_paragraph(_PRIVACY, body))
    story.append(_paragraph(
        "Counts apply to the comparison coverage shown. Unavailable counts are not zero. "
        "Possible explanations are hypotheses. Verify the underlying evidence before assigning a cause.", body
    ))
    def page(canvas, doc):
        canvas.saveState()
        width, height = letter
        canvas.setFillColor(accent)
        canvas.rect(doc.leftMargin, height - 47, 28, 3, stroke=0, fill=1)
        canvas.setFont(bold, 8)
        canvas.drawString(doc.leftMargin + 36, height - 48, "INVESTIGATION REPORT")
        canvas.setStrokeColor(colors.HexColor("#D8E5E2"))
        canvas.line(doc.leftMargin, 40, width - doc.rightMargin, 40)
        canvas.setFont(regular, 8)
        canvas.setFillColor(muted)
        canvas.drawString(doc.leftMargin, 27, "Local masked export")
        canvas.drawRightString(width - doc.rightMargin, 27, f"Page {doc.page}")
        canvas.restoreState()

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=letter, leftMargin=46, rightMargin=46, topMargin=65, bottomMargin=55,
        title=TITLE, author="Data Pipeline Investigation Assistant", subject="Masked saved investigation report",
    )
    document.build(story, onFirstPage=page, onLaterPages=page)
    return _bounded(buffer.getvalue())
