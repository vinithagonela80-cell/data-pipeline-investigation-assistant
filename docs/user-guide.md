# User guide

Start from [Windows setup](../README.md#windows-setup). Use synthetic or authorized CSV files and non-sensitive labels and notes. Review the [configured limits](architecture.md#configured-limits) before exporting data.

## Create a case and run

1. Enter a **New case name** in the sidebar and select **Create case**. Confirm the case under **Active case**.
2. In **Investigation**, select **Upload CSVs**. Set **Number of checkpoints**, then upload one CSV in each slot. Give each checkpoint a unique printable name and assign distinct positions starting at 1. The positions determine the pipeline sequence. Lowering the count removes trailing upload slots, while keeping the relative order of retained checkpoints.
3. Review the row, column, and empty-field counts. Use comma-delimited UTF-8 text with a nonblank, unique header per column and a consistent number of fields per row. A header-only CSV represents zero records.
4. Under **Default business key**, select a stable identifier, such as **order_id**, or select all components of a composite key in order, such as **warehouse**, then **sku**. Each complete key must identify one row in each checkpoint. All key components must be present, and whitespace-only or empty components block matching.
5. Review **Transition N settings**, and **Source-to-final settings** if shown. Use **Business key in the earlier checkpoint** when the default fields do not match that pair. Click **Run investigation**.

Values are compared as exact text. For example, **0007** differs from **7**, and **1.00** differs from **1**. Blank fields stay distinct from literal **NULL**. A blank key is invalid; blank non-key fields can be compared. Export identifiers as strings so their formatting survives.

## Resolve input and schema problems

- **Invalid CSV:** Review the checkpoint and error message. Replace the file or correct the setup. Use **Record blocked attempt** to save the validation evidence when useful.
- **Invalid key:** Review missing fields, blank-row positions, and duplicate-key examples for the affected pair. Verify the expected row grain, choose a valid key or repair the extract, and rerun. The app keeps available schema and row evidence even when it blocks matching.
- **Changed schema:** Inspect added, removed, and unmatched fields. If a field was renamed, open the affected pair's settings, enable **Map renamed columns manually**, and choose its **Later column**. Keep mappings one-to-one, including any renamed key component.
- Run again to see the proposed comparison. Select **Approve this comparison** only after verifying the proposed pairs. Review the endpoint separately if it has its own pending decision. Changing the inputs, order, keys, or mappings clears the affected results and approvals.

## Interpret the results

Start with the first observed structural and record-level divergence. Then inspect adjacent transitions in order and check which fields and records were compared. The separate **Source-to-final summary** compares the endpoints directly. It cannot identify the intermediate stage at which a difference appeared.

**Partial coverage** means some evidence is available and one or more comparisons have coverage gaps. A pair awaiting approval or blocked by invalid keys has unavailable counts. **Key presence only** can count missing or additional keys while changed and unchanged counts remain unavailable. If field coverage is incomplete, a zero applies to the fields compared. **Unavailable** in live results and **Not calculated** in history or exports denote missing computations. **Not retained** denotes evidence omitted by the history policy. **Not applicable** denotes a field that does not apply to that finding.

Read **Investigation guidance** as observed evidence, possible explanations, and recommended checks. A difference may be expected. If early comparisons were blocked, a first observed difference later in the sequence leaves earlier stages unresolved.

To add context, open **Code context for transition N**, choose **SQL** or **PySpark**, and enter an optional snippet. The app shows text indicators for recognizable operations. Snippets are session-only, bounded to 8,000 characters, and never executed. Changing the language or approving that transition's schema clears its snippet.

## Cases, history, reports, and deletion

1. Open **History and case details** to choose **Open**, **In Progress**, **Resolved**, or **Closed**, then enter resolution notes and corrective actions. Select **Save case details**. If a form conflict appears, review the refreshed values, re-enter the intended edits, and save again.
2. Select a **Saved run** to see its identifier, timestamp, coverage, and masked evidence. Use **Compare with another run** to compare saved summaries. Inspect settings and coverage before interpreting differences. The original input files are required for a new computation.
3. Select **Prepare PDF and CSV**, then **Download investigation PDF** or **Download findings CSV**. The PDF labels both the saved run's UTC timestamp and the generation timestamp. CSV data contains bounded details with unavailable and omitted values labeled appropriately. Import CSV labels as text when using spreadsheets.
4. To remove a saved run, select it, open **Delete a saved run**, tick **Confirm deletion of this saved run**, then select **Delete selected run**. Uncheck confirmation to cancel before submission. The saved run disappears and deletion activity remains. An open live result can still be shown as unsaved.
5. Select **Reset investigation** to clear the live workflow. Cases and previously saved runs remain in history. [Privacy and retention](architecture.md#privacy-and-retention)

## Synthetic scenarios

### Orders transformation

Select **Synthetic demo**, use **order_id**, and run. **After Join → After Transformation** first shows **1 missing, 1 additional, 2 changed, and 3 unchanged**. The next transition rearranges the rows without changing records. The endpoint summary repeats the transformation counts.

### Inventory reconciliation

Use **Upload CSVs**, choose four slots, and assign the following positions.

| Position and name | File |
|---|---|
| 1 · Received | [01_received.csv](../sample_data/inventory_reconciliation/01_received.csv) |
| 2 · Allocated | [02_allocated.csv](../sample_data/inventory_reconciliation/02_allocated.csv) |
| 3 · Reconciled | [03_reconciled.csv](../sample_data/inventory_reconciliation/03_reconciled.csv) |
| 4 · Published | [04_published.csv](../sample_data/inventory_reconciliation/04_published.csv) |

Select **warehouse**, then **sku**, and run. The first divergence is **Received → Allocated**. For example, **North/0007** changes from 10 to 12 and then returns to 10. Later stages also reverse other changes. The source and final output agree on all four records, while the adjacent results show the intervening changes. [Expected counts for both scenarios](verification.md#expected-comparison-counts)

## Authorized Databricks pipeline extracts

Use an approved workspace and obtain permission to read the sources, export the result, and transfer it to the local machine. The assistant receives CSV files by upload. Direct Databricks and Snowflake connections are outside its scope.

For every checkpoint, select equivalent records from the **same batch** or time window. For example, a synthetic inventory pipeline could use **batch_id = 'DEMO-001'** at every stage, then select **warehouse**, **sku**, **on_hand**, and **state**. Choose the same grain and key components at every stage. Keep IDs as string columns before export. Casting a value that has already lost its leading zeros cannot recover them. Check identifiers in a plain-text editor, use consistent formatting and null serialization, and verify row counts, headers, and file sizes. When reducing an extract, apply a consistent cohort selection across stages instead of independent samples.

**SQL editor.** Query the authorized checkpoint from a SQL warehouse. In the result table's tab menu, choose the CSV download option. Check the exported file against the intended row count. Download availability can be controlled by workspace settings. [SQL editor query results](https://learn.microsoft.com/en-us/azure/databricks/sql/user/sql-editor/results) · [Workspace download settings](https://learn.microsoft.com/en-us/azure/databricks/admin/workspace-settings/notebooks)

**Notebook result download.** Run a cell returning the selected checkpoint as a table. Open the results tab menu, choose a CSV download option when available, and compare the downloaded row count with the intended extract. Available options can depend on the runtime and result size. [Notebook outputs and downloads](https://learn.microsoft.com/en-us/azure/databricks/notebooks/notebook-outputs#download-results)

**Spark CSV export.** Use authorized Databricks compute that can write to an approved location. The synthetic example below assumes a pre-filtered DataFrame called **checkpoint_df** with string identifiers. Choose a fresh directory for each export. Spark writes a directory of part files. This tiny example uses one partition to produce a single CSV part suitable for one upload.

```python
(checkpoint_df.select("warehouse", "sku", "on_hand", "state")
    .coalesce(1)
    .write.mode("errorifexists")
    .option("header", True)
    .option("escape", '"')
    .option("ignoreLeadingWhiteSpace", False)
    .option("ignoreTrailingWhiteSpace", False)
    .csv("/Volumes/demo_catalog/demo_schema/demo_exports/demo_001_received"))
```

Download the CSV part from the approved volume. Skip Spark metadata files. For partitioned output, produce or assemble one validated CSV for each checkpoint with only one header. Unity Catalog volume access requires the applicable catalog and schema usage permissions plus volume read or write privileges. Verify every completed extract against the [application limits](architecture.md#configured-limits), including the total investigation budget. [Spark CSV writer](https://learn.microsoft.com/en-gb/azure/databricks/pyspark/reference/classes/dataframewriter/csv) · [Volume file downloads](https://learn.microsoft.com/en-us/azure/databricks/volumes/volume-files#download-files-from-a-volume) · [Unity Catalog volume privileges](https://learn.microsoft.com/en-us/azure/databricks/volumes/privileges)
