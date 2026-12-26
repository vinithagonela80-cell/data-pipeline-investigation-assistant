from contextlib import ExitStack
from io import BytesIO
from pathlib import Path

import pytest

from pipeline_investigation.comparison import PairLimits, compare_checkpoints
from pipeline_investigation.guidance import MAX_CONTEXT_CHARS, code_indicators, for_investigation, for_pair
from pipeline_investigation.history import HistoryStore
from pipeline_investigation.ingestion import read_checkpoint
from pipeline_investigation.investigation import CheckpointInput, investigate


def pair(before, after, **settings):
    return compare_checkpoints(
        read_checkpoint("Earlier", BytesIO(before)),
        read_checkpoint("Later", BytesIO(after)),
        "id", **settings,
    )


def test_orders_guidance_links_only_affected_transition_to_evidence():
    samples = Path(__file__).resolve().parents[1] / "sample_data"
    with ExitStack() as stack:
        result = investigate([
            CheckpointInput(name, stack.enter_context((samples / f"orders_{name}.csv").open("rb")))
            for name in ("source", "after_join", "after_transformation", "final")
        ], key_columns=("order_id",))
    earlier, changed, later = for_investigation(result)
    assert earlier.suggestions == later.suggestions == ()
    assert (changed.before_position, changed.after_position) == (2, 3)
    rules = {item.rule: item for item in changed.suggestions}
    assert tuple(rules) == ("missing_keys", "additional_keys", "changed_values", "empty_cells")
    assert rules["missing_keys"].evidence == "Missing keys (earlier checkpoint only): 1."
    assert rules["additional_keys"].evidence == "Additional keys (later checkpoint only): 1."
    assert "Changed shared-key records: 2" in rules["changed_values"].evidence
    assert "1 became empty" in rules["empty_cells"].evidence
    assert all(item.next_step and "could" in item.possible_explanation for item in rules.values())


def test_empty_fields_use_retained_cell_evidence_and_distinguish_literal_null():
    before = b"id,v,n\n1,NULL,\n2,,NA\n3,North,\n"
    after = b"id,v,n\n1,,South\n2,NULL,NA\n3,North,\n"
    result = for_pair(pair(before, after))
    empty = next(item for item in result if item.rule == "empty_cells")
    assert "1 became empty, 2 became nonempty" in empty.evidence
    assert "only details retained by the comparison engine" in empty.limitation
    limited = for_pair(pair(before, after, limits=PairLimits(max_findings=1)))
    assert "Changed shared-key records: 2" in next(item.evidence for item in limited if item.rule == "changed_values")
    limited_empty = next(item for item in limited if item.rule == "empty_cells")
    assert "1 became empty, 0 became nonempty" in limited_empty.evidence
    assert "engine omitted 2 finding details" in limited_empty.limitation
    assert {item.rule for item in for_pair(pair(before, after, limits=PairLimits(max_findings=0)))} == {
        "changed_values",
    }


def test_blocked_keys_only_support_key_schema_and_coverage_guidance():
    result = for_pair(pair(b"id,v\n001,A\n001,B\n ,C\n", b"id,n\n002,X\n"))
    assert {item.rule for item in result} == {"coverage", "schema", "invalid_keys", "duplicate_keys"}
    duplicate = next(item for item in result if item.rule == "duplicate_keys")
    assert "duplicate keys 1, rows sharing those keys 2" in duplicate.evidence
    assert "001" not in repr(result)


def test_missing_key_field_guidance_does_not_claim_record_changes():
    result = for_pair(pair(b"id,v\n001,A\n", b"other,v\n001,B\n"))
    assert {item.rule for item in result} == {"coverage", "schema", "invalid_keys"}
    assert "unavailable key fields: 1" in next(item.evidence for item in result if item.rule == "invalid_keys")


@pytest.mark.parametrize(
    ("after", "confirm", "rules"),
    [
        (b"id,v,extra\n1,B,x\n", False, {"coverage", "schema"}),
        (b"id,v,extra\n1,B,x\n", True, {"coverage", "schema", "changed_values"}),
        (b"id,other\n2,B\n", True, {"coverage", "schema", "missing_keys", "additional_keys"}),
    ],
)
def test_record_guidance_respects_comparison_coverage(after, confirm, rules):
    result = for_pair(pair(b"id,v\n1,A\n", after, confirm_schema=confirm))
    assert {item.rule for item in result} == rules
    assert not next(item for item in result if item.rule == "coverage").possible_explanation


def test_unchanged_comparison_produces_no_causal_suggestions():
    assert for_pair(pair(b"id,v\n1,NA\n", b"id,v\n1,NA\n")) == ()


@pytest.mark.parametrize(
    ("language", "snippet"),
    [
        ("SQL", "SELECT COUNT(*) FROM a JOIN b ON a.id=b.id WHERE a.id IS NOT NULL UNION SELECT 0"),
        ("PySpark", "a.join(b).filter(condition).groupBy('id').agg(total).unionByName(b).fillna(0)"),
    ],
)
def test_code_indicators_recognize_common_operations(language, snippet):
    assert code_indicators(language, snippet) == ("Joins", "Filters", "Aggregations", "Unions", "Null handling")


@pytest.mark.parametrize(
    ("language", "snippet"),
    [
        ("SQL", "SELECT 'JOIN WHERE COUNT( UNION COALESCE(' AS label -- JOIN\n/* WHERE */"),
        ("SQL", 'SELECT "join", `union`, [where] FROM t'),
        ("PySpark", '# orders.join(b).filter(x)\ntext = "x.groupby(y).union(t).fillna(1)"'),
        ("PySpark", 'text = """orders.join(other)\norders.filter(x)"""'),
        ("PySpark", 'print("unterminated text: orders.join(other)'),
    ],
)
def test_code_indicator_does_not_use_literal_or_comment_text(language, snippet):
    assert code_indicators(language, snippet) == ()


def test_executable_looking_snippet_remains_inert(tmp_path):
    marker = tmp_path / "should-not-exist"
    snippet = f"__import__('pathlib').Path({str(marker)!r}).write_text('used'); orders.join(other)"
    assert code_indicators("PySpark", snippet) == ("Joins",)
    assert not marker.exists()


def test_optional_context_bounds_and_language():
    assert code_indicators("SQL", "") == ()
    assert code_indicators("PySpark", " " * MAX_CONTEXT_CHARS) == ()
    with pytest.raises(ValueError, match="8,000"):
        code_indicators("SQL", " " * (MAX_CONTEXT_CHARS + 1))
    with pytest.raises(ValueError, match="SQL or PySpark"):
        code_indicators("Python", "")


def test_pyspark_null_indicator_requires_same_method_chain():
    assert code_indicators("PySpark", "a.na.help(); b.drop('column')") == ()
    assert code_indicators("PySpark", "orders.na.drop(); orders.na.fill(0)") == ("Null handling",)


@pytest.mark.parametrize(
    ("language", "snippet", "expected"),
    [
        ("SQL", "-- SELECT UNION\rSELECT * FROM a JOIN b ON a.id=b.id", ("Joins",)),
        ("PySpark", "# a.union(b)\ra.filter(active)", ("Filters",)),
    ],
)
def test_carriage_return_ends_line_comment(language, snippet, expected):
    assert code_indicators(language, snippet) == expected


def test_saved_empty_cell_guidance_discloses_history_has_fewer_examples(tmp_path):
    before = "id,v\n" + "".join(f"SYNTH_KEY_{i},BEFORE_VALUE\n" for i in range(120))
    after = "id,v\n" + "".join(f"SYNTH_KEY_{i},{'AFTER_VALUE' if i < 100 else ''}\n" for i in range(120))
    result = investigate([
        CheckpointInput("Before", BytesIO(before.encode())),
        CheckpointInput("After", BytesIO(after.encode())),
    ], key_columns=("id",))
    store = HistoryStore(tmp_path / "history.sqlite3")
    store.initialize()
    case_id = store.create_case("Synthetic")
    run = store.get_run(case_id, store.save_run(case_id, result))
    findings = run.result["transitions"][0]
    assert findings["history_omitted_findings"] == 20
    assert findings["counts"]["changed"] == 120
    empty = next(item for item in run.result["guidance"][0]["suggestions"] if item["rule"] == "empty_cells")
    assert "20 became empty" in empty["evidence"]
    assert "Saved history may keep fewer examples" in empty["limitation"]
    assert all(word not in store.path.read_bytes() for word in (b"SYNTH_KEY_", b"BEFORE_VALUE", b"AFTER_VALUE"))
