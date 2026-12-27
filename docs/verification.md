# Verification and evaluation evidence

This page records the published E012 and E013 evidence. Counts and timings identify the specific runs or experiments described here.

## Approved requirements traceability

All ten [approved MVP requirements](requirements.md) were implemented and verified within the local, single-user CSV scope.

| ID | Verified behavior | Code and tests |
|---|---|---|
| R01 | Named uploads, explicit order, replacement, and retained order on reduction | [Streamlit setup](../app.py), [app tests](../tests/test_app.py), [inventory workflow](../tests/test_inventory_workflow.py) |
| R02 | Text and composite keys, blank and duplicate detection, unavailable-key blocking | [Comparison](../pipeline_investigation/comparison.py), [key tests](../tests/test_comparison.py) |
| R03 | Added and removed fields, one-to-one mapping, explicit approval, and invalidation after edits | [Comparison](../pipeline_investigation/comparison.py), [mapping and approval tests](../tests/test_app.py) |
| R04 | Exact adjacent counts and bounded affected-field evidence, with before/after values in live results | [Comparison tests](../tests/test_comparison.py) |
| R05 | Separate structural and first observed record divergence, row and empty-field evidence, independent endpoint, and qualified coverage | [Investigation](../pipeline_investigation/investigation.py), [investigation tests](../tests/test_investigation.py) |
| R06 | Deterministic evidence-linked guidance and inert SQL/PySpark context | [Guidance](../pipeline_investigation/guidance.py), [guidance tests](../tests/test_guidance.py) |
| R07 | Masked PDF and CSV, saved-run identity and UTC timestamp, correct coverage and omission disclosure | [Reporting](../pipeline_investigation/reporting.py), [reporting tests](../tests/test_reporting.py) |
| R08 | Timestamped runs and activity, blocked attempts, reruns as new attempts, history comparison, exports, and confirmed deletion | [History](../pipeline_investigation/history.py), [transaction tests](../tests/test_history.py), [UI tests](../tests/test_app.py) |
| R09 | Four case statuses, notes, corrective actions, and a stale-form safeguard | [Case UI](../pipeline_investigation/history_ui.py), [case workflow tests](../tests/test_app.py) |
| R10 | Localhost access and bounded CSV inputs | [Streamlit configuration](../.streamlit/config.toml), [ingestion tests](../tests/test_ingestion.py), [invalid upload tests](../tests/test_inventory_workflow.py) |

## Acceptance and final review

- **E012 acceptance.** Tested the orders and inventory scenarios, malformed and oversized uploads, invalid keys, explicit schema approval, case updates, stale exports, and confirmed deletion. Verified reset and persistence through a real localhost Streamlit restart with an isolated history database. The two corrected defects involved consecutive case saves and reversed retained order after reducing checkpoint count. The published E012 verification recorded **273 tests passed in 99.41 seconds**. [E012 commit](https://github.com/vinithagonela80-cell/data-pipeline-investigation-assistant/commit/239dc2a6da117c4967ad3a5c0c8c1de0d236a32d)
- **E013 final review.** Corrected partial coverage when adjacent comparisons are blocked but an independent endpoint succeeds. Kept the live result available after deleting its saved run while clearing the saved status and downloads. Added a stale-form conflict check to protect newer case details. Rechecked historical compatibility, export privacy, and both synthetic scenarios. The final E013 publication run recorded **282 tests passed in 39.78 seconds**. Its focused run passed **26 tests in 6.89 seconds**. [E013 commit](https://github.com/vinithagonela80-cell/data-pipeline-investigation-assistant/commit/15388ae5f2b98a1702282ec003e914ecbab94fa0)

## Expected comparison counts

| Scenario and comparison | Missing | Additional | Changed | Unchanged |
|---|---:|---:|---:|---:|
| Orders Source → After Join | 0 | 0 | 0 | 6 |
| After Join → After Transformation | 1 | 1 | 2 | 3 |
| After Transformation → Final Output | 0 | 0 | 0 | 6 |
| Orders Source → Final Output | 1 | 1 | 2 | 3 |
| Inventory Received → Allocated | 1 | 1 | 1 | 2 |
| Allocated → Reconciled | 0 | 0 | 2 | 2 |
| Reconciled → Published | 1 | 1 | 1 | 2 |
| Inventory Received → Published | 0 | 0 | 0 | 4 |

The first observed record divergence is orders transition 2 and inventory transition 1. All these baseline comparisons are completed. An endpoint can agree even though an intermediate checkpoint differed and a later stage reversed the change.

## Performance on Windows

E012 used a Windows laptop with **8 GiB installed** and **7.79 GiB visible to Windows**. System-wide available memory was approximately 1.08–1.10 GiB at the start of the completed benchmark batches.

| Workload | Checkpoints × rows per checkpoint × columns | Total input | Investigation | Peak worker memory | Outcome |
|---|---:|---:|---:|---:|---|
| Small | 4 × 500 × 8 | 0.30 MiB | 16 ms | 119.65 MiB | Completed |
| Reduced moderate | 4 × 2,000 × 12 | 1.83 MiB | 89 ms | 130.27 MiB | Completed |
| Narrow near row limit | 2 × 24,500 × 2 | 0.70 MiB | 223 ms | 135.93 MiB | Completed |
| Denser trial | 4 × 5,000 × 16 | 6.18 MiB | Unavailable | 157.77 MiB at stop | Stopped at 0.985 GiB system memory available |

Workloads ran sequentially in fresh Python worker processes and used synthetic CSVs. Durations cover the keyed investigation after file reads. Preview, browser rendering, SQLite saves, and exports were outside this measurement. Windows **K32GetProcessMemoryInfo** reported each worker's peak resident working set, including Python and imports. This measures one worker process. Total application and browser memory were outside the measurement. **GlobalMemoryStatusEx** measured system-wide available physical memory separately. The run stopped when availability fell below the 1 GiB guard. The narrow trial reached 98% of the per-file row limit. The full 20 MiB or 1,000,000-cell cumulative workload capacity remains unverified. [Configured input and output guards](architecture.md#configured-limits)

## Manual investigation experiment

In the project owner's single synthetic-scenario experiment, manual investigation took approximately **11 minutes**, with **2 of 4** comparison summaries correct. The application-assisted attempt took approximately **1 minute to configure and submit**, with **4 of 4** summaries correct. The timings use different endpoints. The participant had prior familiarity with the scenario, and the experiment used one synthetic example. These observations support a comparison of the recorded outputs and do not establish a precise productivity improvement.
