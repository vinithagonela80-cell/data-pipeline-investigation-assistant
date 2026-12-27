# Application architecture

The application runs locally from one Python environment. Streamlit binds to **127.0.0.1** with usage statistics disabled. The intended operating model is one user working in an active browser session.

```mermaid
flowchart TD
    Upload["Ordered CSV uploads or synthetic fixtures"] --> UI["Streamlit investigation"]
    UI --> Ingest["CSV validation and text preservation"]
    Ingest --> Engine["Adjacent and endpoint comparisons"]
    Engine --> Live["Live results and coverage"]
    Engine --> Rules["Evidence-based guidance"]
    Rules --> Live
    Snippet["Optional SQL or PySpark text"] --> Lexical["Session-only text indicators"]
    Lexical --> UI
    Engine --> Snapshot["Masked run snapshot"]
    Rules --> Snapshot
    Snapshot --> DB["Local SQLite: cases, runs, activity"]
    DB --> History["Case history and saved comparisons"]
    History --> Exports["In-memory PDF and CSV downloads"]
```

## Components and data flow

| Component | Responsibility |
|---|---|
| [Streamlit entry point](../app.py) | Collects names, positions, files, keys, and mappings. Reducing the slot count removes trailing upload slots and preserves the retained order. Changes to the investigation invalidate affected approvals and live results. |
| [CSV ingestion](../pipeline_investigation/ingestion.py) | Reads inputs with byte bounds, validates UTF-8 with optional BOM, headers, quoting, row widths, and limits. Values remain text. Empty fields and literal values such as **NULL** stay distinguishable. |
| [Pair comparison](../pipeline_investigation/comparison.py) | Uses ordered text keys or composite tuples. Blank components, duplicate keys, and unavailable key mappings block record matching for the pair. Changed schemas require explicit approval. Pandas compares approved non-key fields by exact text. |
| [Investigation engine](../pipeline_investigation/investigation.py) | Holds validated checkpoints during one invocation and compares adjacent pairs in order. For three or more checkpoints it computes an independent endpoint with separate settings. For two checkpoints the UI reuses the comparison. It separates structural differences from the first observed record-level divergence. |
| [Guidance](../pipeline_investigation/guidance.py) | Uses deterministic rules to link observations to possible explanations and checks. Optional code indicators recognize lexical patterns such as joins and filters. The app never executes snippets or uses them to establish causation. |
| [History storage](../pipeline_investigation/history.py) and [interface](../pipeline_investigation/history_ui.py) | Manage cases, versioned run summaries, activity, and explicit deletion. Saved comparisons disclose differences in recorded settings and coverage. Matching metadata cannot establish input equivalence. |
| [Reporting](../pipeline_investigation/reporting.py) | Builds a ReportLab PDF summary and structured CSV from a selected saved run. PDF includes saved-run and report-generation UTC timestamps. Current case details are labeled separately. CSV separates comparisons, retained findings, and input-blocked validation where applicable. |

A usable endpoint can coexist with blocked adjacent comparisons. The overall outcome then shows **Partial coverage**. The endpoint reports its own coverage and counts, and the first record-level divergence cannot be localized if adjacent matching never ran. Pending schema decisions, presence-only matching, and comparisons over a subset of fields retain their distinct labels. See the [interpretation guide](user-guide.md#interpret-the-results).

## Transactions and saved evidence

SQLite uses parameterized statements and foreign-key enforcement. A run and its activity entry commit together with the case timestamp update and, when applicable, its schema-approval event. Case edits check the submitted baseline inside the write transaction and commit detail changes and activity together. A stale form prompts the user to review the refreshed values and re-enter the edits. Confirmed deletion removes the selected run and records the action in one transaction. Its run ID and existing activity can remain in the audit trail.

Each explicit run or schema approval creates an attempt; input validation failures can be retained via **Record blocked attempt**. Current results, uploads, and snippet text live in the session. Reset clears the current workflow, while saved snapshots reopen without uploads. New computation requires the original CSVs or fresh extracts. Prepared downloads belong to the selected case and run; selecting another run, updating case details, or deleting a run invalidates the affected preparation.

## Privacy and retention

- On Windows the application stores history in **%LOCALAPPDATA%\Data Pipeline Investigation Assistant\history.sqlite3**. This is unencrypted local SQLite storage. Keep the database, backups, and downloads private.
- Saved runs retain timestamps, settings, coverage, aggregate counts, masked labels, and bounded finding summaries. Original CSV files, raw keys, before/after record values, and code snippets are omitted. Earlier snapshots stay intact when newer presentation logic clarifies their coverage.
- Pattern-based redaction covers recognizable forms of some addresses, paths, and credentials. It cannot reliably detect all sensitive labels or free text. Avoid entering identifiable, confidential, or secret information in names, headers, and notes.
- PDFs and CSVs are generated in memory. CSV quotes fields and prefixes recognized formula-like text with an apostrophe. Import text columns as text to preserve leading zeros, and take care when resaving in a spreadsheet. PDF characters outside the bundled font appear as Unicode escapes.
- Deletion is application-level. It removes the saved run from the application and retains an activity entry. Copies already downloaded or backed up are managed separately.

## Configured limits

| Scope | Limits |
|---|---|
| Per checkpoint | 5 MiB, 25,000 data rows, 50 columns, 1,000,000 data cells, and 16,384 characters per field |
| Per investigation | 2–8 checkpoints, 20 MiB total, and 1,000,000 data cells total |
| Per pair | 20 MiB and 1,000,000 data cells, with up to 1,000 live finding details and 20 key examples per validation category |
| Saved and exported | Up to 100 masked finding summaries per comparison, 2 MiB per PDF or CSV export |
| Optional context | Up to 8,000 characters per adjacent transition |

These are input and output guards. [Measured workloads and memory limitations](verification.md#performance-on-windows) are documented separately.
