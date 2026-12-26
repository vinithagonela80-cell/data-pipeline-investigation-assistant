# Data Pipeline Debugging & Investigation Assistant

A local-first Python application for data engineers investigating ETL or ELT pipelines that ran successfully but produced unexpected data.

Compare ordered CSV checkpoints, identify where a difference was first observed, and inspect the records and columns that changed. The engineer determines whether an observed difference is expected.

## Run locally

From the project folder, with the approved requirements installed in `.venv`:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501). Select **Synthetic demo**, then **Run investigation**. The first observed record difference is at **After Join → After Transformation**. For your own CSVs, assign checkpoint names and positions, choose a business key, and use the transition settings to map renamed columns. Review schema differences before approving a comparison. Replacing an upload or changing the order, keys, or mappings clears earlier approvals and results.

In results, each key component has its own column. Quoted text preserves leading zeros and whitespace. Empty value marks an empty CSV field, and Not applicable marks a field that does not apply to that finding.

Uploads and results are session-scoped. **Reset investigation** clears the current setup and results. Streamlit binds to localhost with usage statistics disabled in the project configuration.

## Development status

CSV ingestion, pairwise and ordered checkpoint comparisons, and the Streamlit workflow are implemented. Persistent case and run history, downloadable reports, and SQL or PySpark context are pending. Parquet, Excel, and multi-user access remain outside the core MVP.

The approved stack uses Python, Pandas, Streamlit, SQLite, ReportLab, and pytest. The comparison engine is independent of the UI.

- [Approved requirements](docs/requirements.md)
- [Proposed architecture](docs/architecture.md)
- [Development instructions](AGENTS.md)
