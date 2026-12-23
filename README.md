# Data Pipeline Debugging & Investigation Assistant

A planned local-first Python application for data engineers investigating ETL or ELT pipelines that ran successfully but produced unexpected data.

An engineer supplies ordered CSV checkpoints and selects the business key that identifies a record. The proposed workflow compares adjacent checkpoints, shows which keys and values changed, identifies where a difference was first observed, and records the evidence for follow-up. Rule-driven suggestions are labelled as possible causes. The engineer confirms the cause and resolution.

## Approved MVP

- Named, ordered CSV checkpoints, single or composite business keys, schema review, and manual column mapping.
- Adjacent comparisons, a supplemental source-to-final summary, and separate structural and record-level divergence indicators.
- Evidence-linked possible causes and optional SQL or PySpark text that stays inert.
- Local cases and timestamped run history, reruns, PDF summaries, and detailed CSV exports.
- Single-user localhost operation, bounded inputs, and explicit disclosure of incomplete comparisons and truncated findings.

The planned stack is Python, Pandas, Streamlit, SQLite, ReportLab, and pytest. A standalone comparison engine will feed the Streamlit UI, private SQLite history, and report generation. The walkthrough will use synthetic e-commerce orders.

## Development status

**Repository foundation only.** The application is not implemented or runnable. Dependency compatibility and exact pins will be verified during the E005 environment smoke test. Parquet, Excel, and multi-user access are future enhancements. A PySpark demonstration and advanced code inspection depend on core MVP completion and feasibility.

- [Approved requirements](docs/requirements.md)
- [Proposed architecture](docs/architecture.md)
- [Development instructions](AGENTS.md)
