# Data Pipeline Debugging & Investigation Assistant

A successful ETL or ELT job can still produce unexpected data. This local application helps data engineers, pipeline operators, and QA analysts compare CSV extracts from successive pipeline stages, locate the first observed difference, and document what to check next.

## What the MVP does

- Compare two to eight named, ordered CSV checkpoints by a single or composite business key.
- Flag blank or duplicate keys and schema changes. Confirm comparable fields explicitly and map renamed columns one-to-one.
- Inspect missing, additional, changed, and unchanged records, with bounded live examples and separate adjacent and source-to-final coverage.
- Review evidence-based hypotheses and optional session-only SQL or PySpark text indicators.
- Keep cases, activity and masked run summaries in local SQLite. Reopen and compare saved runs or download masked PDF and CSV reports.

Streamlit handles the interface. An independent Python and Pandas engine validates and compares checkpoints. SQLite stores masked evidence, and ReportLab renders PDF exports. [Architecture and data handling](docs/architecture.md)

## Windows setup

The verified environment uses Python **3.14.11**, Pandas **3.1.2**, Streamlit **1.69.0**, ReportLab **5.2.0**, and pytest **9.2.0**. SQLite comes from Python's **sqlite3** standard-library module. Install Git and the verified Python version before starting. Run these commands in PowerShell from a directory where you want the clone.

```powershell
git clone https://github.com/vinithagonela80-cell/data-pipeline-investigation-assistant.git
Set-Location data-pipeline-investigation-assistant
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --index-url https://pypi.org/simple -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
```

Check that **python --version** reports Python 3.14.11 before creating the environment. If it selects another version, put Python 3.14.11 on your PATH or invoke that interpreter directly with **-m venv .venv**. The development manifest includes the runtime requirements and pytest. For an application-only environment, install [requirements.txt](requirements.txt) instead.

Start the application from the repository root.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501) on the same computer. This loopback address serves the local process. If the port is occupied, rerun the command with **--server.port 8502** and open that port instead. Stop the process with **Ctrl+C**.

Run the tests from the repository root using the development dependencies.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider
```

## Continuous integration

The **Windows tests** workflow runs on pushes to **main**, pull requests targeting **main**, and manual dispatch. It sets up Python 3.14.11, installs the development requirements, checks dependency consistency, and runs the full pytest suite. Tests use synthetic fixtures and temporary databases.

Once the workflow is published, open the repository's **Actions** tab, select **Windows tests**, and open a run to view its result and step logs. From the workflow page, users with the required repository access can select **Run workflow** for a manual run. [Workflow configuration](.github/workflows/tests.yml)

## Quick start with synthetic orders

1. In the sidebar, enter **Synthetic orders** as the **New case name** and select **Create case**.
2. In **Investigation**, select **Synthetic demo**. Keep **order_id** as the default key and select **Run investigation**.
3. Open **Transition 2**. **After Join → After Transformation** is the first observed record-level divergence, with **1 missing, 1 additional, 2 changed, and 3 unchanged**. The source-to-final summary has the same counts.
4. Open **History and case details**, select the saved run, and use **Prepare PDF and CSV** to make its download buttons available.

The [user guide](docs/user-guide.md) walks through manual uploads, the inventory scenario, schema approval, and authorized Databricks extracts. [Verification and benchmark results](docs/verification.md) provide all expected counts and the evidence for each [approved requirement](docs/requirements.md).

## Limits and future enhancements

Input is UTF-8 CSV. Comparisons use exact text, so leading zeros, case, whitespace, and formatting can affect results. Guidance offers hypotheses for an engineer to verify. The app runs as a single-user localhost workflow with unencrypted local SQLite history. Use non-sensitive labels and notes. [Privacy, retention, and configured limits](docs/architecture.md#privacy-and-retention)

Configured input guards are separate from demonstrated laptop capacity. Parquet and Excel input, multi-user access, direct Databricks or Snowflake connectivity, and advanced code analysis are outside the MVP. Parquet, Excel, and advanced analysis are possible future enhancements. An optional Spark demonstration would require a separate environment and verification.
