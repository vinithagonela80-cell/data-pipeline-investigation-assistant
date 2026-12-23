# Project instructions

Build a local-first, single-user investigation assistant for data engineers troubleshooting successful ETL or ELT runs that produced unexpected outputs. Compare manually supplied CSV checkpoints in pipeline order. Help the engineer locate and document an observed divergence and investigate possible causes.

## Approved scope

1. **R01 · Inputs.** Upload at least two named CSV checkpoints. Support ordering, adding, replacing, and removing them.
2. **R02 · Keys.** Support single and composite business keys. Flag blank/null and duplicate keys, block ambiguous pair matching, and preserve safe schema and count checks.
3. **R03 · Schema.** Show added, removed, and incompatible fields. Allow manual one-to-one mapping and pause for a decision to edit inputs or compare approved fields.
4. **R04 · Records.** Compare consecutive checkpoints. Count missing, additional, changed, and unchanged records where supported. Show impacted fields and before/after values.
5. **R05 · Investigation.** Show first observed divergence, source-to-final summary where valid, row and null counts, and duplicate-key findings. Disclose limited and blocked comparisons.
6. **R06 · Context.** Suggest evidence-linked possible causes. Accept optional SQL or PySpark text per transition. Uploaded code must remain inert.
7. **R07 · Reports.** Export a readable PDF summary and a detailed CSV with run identity, settings, findings, and coverage or truncation as applicable. Include the run timestamp in the downloadable PDF investigation report.
8. **R08 · History.** Preserve timestamped runs and settings locally, including blocked investigation attempts. Record schema decisions, case status changes, and changes to resolution notes or corrective actions as timestamped local history events. Reopen, compare, rerun as a new run, export, and confirm manual deletion.
9. **R09 · Cases.** Support Open, In Progress, Resolved, and Closed. Record human-entered resolution notes, corrective action, and timestamps.
10. **R10 · Access and limits.** Use a single-user localhost app without login. Enforce safe input limits and explain unsupported inputs.

CSV is required. Parquet and Excel support and multi-user access remain outside the core MVP. Review a separate PySpark demo or advanced code inspection only after the core is verified. Production connections, external AI dependencies, and automated production modifications are out of scope.

## Architecture and comparison

- Keep the comparison engine independent of Streamlit and SQLite. Separate ingestion, pairwise comparison, investigation orchestration, persistence, and exports. Use one versioned run-result model for UI, reports, and history.
- Preserve CSV values as text, including leading zeros, case, and nonblank whitespace. Match composite keys as ordered tuples. Reject keys with empty or whitespace-only components and block pairs with duplicates. Preserve literal null-like tokens as text.
- Treat empty non-key fields as missing and compare nonempty fields by exact text. Disclose that formatting differences such as `1` versus `1.00` count as changes. Use only confirmed mappings and comparable columns. Label presence-only results when values cannot be compared.
- Report structural and record-level divergence separately. Qualify observed divergence when earlier coverage is incomplete. Keep source-to-final comparison supplemental. Label suggestions as possible causes with supporting evidence. The engineer confirms the cause and corrective action.

## Development and verification

- Implement approved slices in small, reviewable changes. Review diffs and test results before proposing commits or scope changes. Keep dependency pins pending the E005 Windows environment smoke test in a dedicated virtual environment.
- Use deterministic synthetic fixtures, pytest, and a Windows test workflow. Cover invalid keys and mappings, exact counts, partial coverage, rerun history, export consistency, and privacy. Measure memory before publishing supported capacities. Compare the synthetic orders demonstration with a manual investigation using the same data.
- Record genuine evidence across Understand, Plan, Build, Test, Review, Document, Ship, and Automate. Capture actual commands, outcomes, failures, fixes, owner decisions, and commit or workflow links where available. Record displayed model, effort, and usage only when observed. Keep raw records private.

## Security and privacy

- Bind the app to localhost. Process inputs locally and read-only. Never execute, evaluate, or pass uploaded SQL or PySpark text to an interpreter, database, shell, or external service.
- Keep live SQLite data, uploads, reports, credentials, private evidence, and raw transcripts outside published material. Use synthetic data and code in public examples, tests, and prompts. Review staged paths and their contents before any authorized commit or publication.
- Preserve bounded historical findings with timestamps and settings. Disclose omitted details. Keep original uploads transient and require re-upload as needed. Persist optional code only with explicit user approval. Apply masking consistently, validate paths, and neutralize spreadsheet formulas at the export boundary.
