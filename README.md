# Data Pipeline Debugging & Investigation Assistant

A local-first Python application for data engineers investigating ETL or ELT pipelines that ran successfully but produced unexpected data.

Compare ordered CSV checkpoints, identify where a difference was first observed, and inspect the records and columns that changed. The engineer determines whether an observed difference is expected.

## Run locally

From the project folder, with the approved requirements installed in `.venv`:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501). Create or select a case in the sidebar, select **Synthetic demo**, then click **Run investigation**. The first observed record difference is at **After Join → After Transformation**. For your own CSVs, assign checkpoint names and positions, choose a business key, and use the transition settings to map renamed columns. Review schema differences before approving a comparison. Replacing an upload or changing the order, keys, or mappings clears earlier approvals and results.

In results, each key component has its own column. Quoted text preserves leading zeros and whitespace. Empty value marks an empty CSV field, and Not applicable marks a field that does not apply to that finding.

## Investigation guidance

After running an investigation, open the guidance for an affected transition. Observed counts, possible explanations, and recommended checks appear separately. When record coverage is limited, review the coverage guidance before drawing conclusions. Empty-field change counts describe retained details.

Optional SQL or PySpark snippets accept up to 8,000 characters per transition. The app recognizes common operation tokens as text. It does not run snippets or verify their syntax or behavior. Snippets and indicators are session-only. Changing a snippet's language or approving the associated schema clears that snippet. To reopen previously saved guidance, choose **History and case details**, select a saved run, and look for **Saved investigation guidance** above the saved comparison tables. The first transition with guidance opens by default. Earlier runs display a notice if guidance was not saved.

## Local history

Choose **History and case details** to reopen or compare saved runs, update the case status, or record resolution notes and corrective actions. Use non-sensitive case names and notes. A run or schema approval saves a new attempt under the active case. For invalid CSVs, use **Record blocked attempt** to preserve the validation message. Use the deletion confirmation to remove a selected run. The activity list keeps its run ID and decision events without retaining the deleted result. Saved run comparison shows differences in recorded settings and coverage. Matching metadata cannot verify equivalent source data. A count marked **Not calculated** was unavailable.

History is stored outside the repository at `%LOCALAPPDATA%\Data Pipeline Investigation Assistant\history.sqlite3` on Windows. The database retains UTC timestamps, settings, coverage, exact counts, and masked finding summaries. Original uploads, record keys, and before/after values are omitted. Keep local backups private and re-upload CSVs to run a new comparison. **Reset investigation** clears the active setup and live results while keeping saved history.

## Download investigation exports

In **History and case details**, select the saved run you want to export. Choose **Prepare PDF and CSV**, then download either file. No source CSV upload is needed. The PDF distinguishes the original run timestamp from the report generation time and shows current case details separately from saved observations. Characters outside the PDF font are shown as Unicode escapes.

The CSV contains comparison summary rows with counts and omission totals, masked finding rows with comparison and field identifiers, and a validation row for a run blocked before comparison. **Not calculated**, **Not retained**, and **Not applicable** describe different states. Original record keys and values are omitted. The export cannot say whether an unretained value was empty. A zero is a calculated count.

CSV text is UTF-8 and fields are quoted using standard CSV escaping. Text with a formula-like prefix receives a leading apostrophe for spreadsheet safety. Nonprinting control characters other than tabs and line breaks are shown as Unicode escapes. Inspect the CSV in a text editor or import its identifiers and labels as text to preserve leading zeros. Spreadsheet auto-import can change text, and resaving in a spreadsheet can remove safety escapes. Treat downloaded files as private.

Streamlit binds to localhost with usage statistics disabled.

## Development status

CSV ingestion, pairwise and ordered checkpoint comparisons, the Streamlit workflow, and local case and run history are implemented. Masked PDF and CSV exports are available for saved runs. Parquet, Excel, and multi-user access remain outside the core MVP.

The approved stack uses Python, Pandas, Streamlit, SQLite, ReportLab, and pytest. The comparison engine is independent of the UI.

- [Approved requirements](docs/requirements.md)
- [Proposed architecture](docs/architecture.md)
- [Development instructions](AGENTS.md)
