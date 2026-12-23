# MVP requirements

| ID | Required behavior |
|---|---|
| R01 | Accept at least two named CSV checkpoints and allow ordering, addition, replacement, and removal. |
| R02 | Match single or composite text keys. Flag blank/null and duplicate keys. Block ambiguous pairs while retaining reliable schema and count evidence. |
| R03 | Show added, removed, and incompatible fields. Require confirmation for schema differences and support one-to-one mappings or a return to editing. |
| R04 | Compare consecutive checkpoints and report missing, additional, changed, and unchanged records where supported. Include affected columns and before/after values. |
| R05 | Report the first observed difference and its coverage, separate structural and record-level findings, and provide valid endpoint comparisons and row, null, and duplicate counts. |
| R06 | Tie possible causes to observed evidence and accept inert optional SQL/PySpark text by transition. |
| R07 | Export PDF summaries and CSV findings with run identity, settings, evidence, limitations, and possible causes as applicable. Include the run timestamp in the downloadable PDF investigation report. |
| R08 | Retain timestamped local runs and settings, including blocked investigation attempts. Record schema decisions, case status changes, and changes to resolution notes or corrective actions as timestamped local history events. Reopen and compare results, rerun as a new run, and allow export and confirmed deletion. |
| R09 | Support Open, In Progress, Resolved, and Closed, with human-entered resolution notes, corrective action, and timestamps. |
| R10 | Run on localhost for one user without login. Enforce safe input limits and explain rejected or unsupported inputs. |

Acceptance will use deterministic synthetic orders checkpoints and a manual comparison using the same files. Verify results and timings, blocked matching and schema mapping, history preservation, report agreement, and retention and masking choices. Treat provisional size and detail limits as measurement targets until tested.
