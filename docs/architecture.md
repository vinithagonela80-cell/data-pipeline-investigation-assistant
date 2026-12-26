# Planned architecture

Streamlit collects ordered CSV checkpoints and confirmed settings. Ingestion validates and preserves text. A UI-independent Pandas engine compares validated pairs. Investigation orchestration determines coverage, identifies first observed divergence, computes a separate endpoint summary where valid, and links diagnostic rules to evidence. A versioned run result feeds the UI, SQLite history, and PDF/CSV exports.

| Component | Responsibility |
|---|---|
| Ingestion | Validate encoding, header, row shape, and resource limits before comparison. Preserve key text and leading zeros. |
| Comparison | Check key completeness, uniqueness, and mappings. Classify keys by presence and compare approved non-key fields by exact text. |
| Investigation | Process adjacent pairs and the separate endpoint summary. Report schema and record divergence, blocked pairs, coverage, and possible causes. |
| Guidance | Derive deterministic suggestions from pairwise evidence and coverage. Optional code indicators are lexical matches. Snippets and indicators remain in the session. |
| History | Store cases, timestamped runs including blocked attempts, and timestamped events for schema decisions, case status changes, and changes to resolution notes or corrective actions in private SQLite. Preserve settings and bounded findings, disclose truncation, and require original files to be re-uploaded as needed. |
| Reporting | Export the saved run result with settings, masking, coverage, and limitations. Include the saved run timestamp in the downloadable PDF investigation report. |
| UI | Confirm schemas and mappings, present evidence, and expose case status, reruns, reports, and confirmed deletion. |

SQLite stores cases, versioned run snapshots, and activity events in separate linked tables outside the repository. A run and its schema-approval event save in one transaction. History retains per-transition aggregate counts and up to 100 masked finding summaries per comparison. Original uploads, record keys, and before/after values are omitted from saved history. New snapshots include value-free guidance as an optional field in result version 1. Existing snapshots remain readable.

The target is Windows with 8 GB RAM. Process one pair at a time and measure peak memory with synthetic data before publishing capacity limits. Use a project virtual environment with Python 3.14.11 as the first candidate, Pandas for comparison, Streamlit for UI, standard-library SQLite for persistence, ReportLab for PDFs, and pytest for verification. Exact pins follow the E005 smoke test. Java, PySpark, and advanced code analysis remain outside the core dependency set.
