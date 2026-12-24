from io import BytesIO
from pathlib import Path

import pytest

from pipeline_investigation.comparison import PairLimits, compare_checkpoints
from pipeline_investigation.ingestion import read_checkpoint
from pipeline_investigation.models import ComparisonStatus, Finding, FindingKind, RecordCounts


def checkpoint(csv_text, name="Orders"):
    return read_checkpoint(name, BytesIO(csv_text.encode()))


@pytest.fixture
def orders():
    sample_dir = Path(__file__).resolve().parents[1] / "sample_data"
    with (sample_dir / "orders_source.csv").open("rb") as source:
        before = read_checkpoint("Orders Source", source)
    with (sample_dir / "orders_after_transformation.csv").open("rb") as source:
        after = read_checkpoint("After Transformation", source)
    return before, after


@pytest.mark.parametrize("reverse", [False, True])
def test_identical_and_reordered_records(reverse):
    before = checkpoint("id,zone\n01,A\n02,B\n")
    after_text = "zone,id\nB,02\nA,01\n" if reverse else "id,zone\n01,A\n02,B\n"
    after = checkpoint(after_text)
    result = compare_checkpoints(before, after, ("id",))
    assert result.status == ComparisonStatus.COMPLETED
    assert result.counts == RecordCounts(0, 0, 2, 0, 2)
    assert result.findings == result.affected_columns == ()


def test_synthetic_orders_expected_evidence(orders):
    result = compare_checkpoints(*orders, ("order_id",))
    assert result.status == ComparisonStatus.COMPLETED
    assert result.before.row_count == result.after.row_count == 6
    assert result.counts == RecordCounts(1, 1, 5, 2, 3)
    assert result.before.null_counts["shipping_zone"] == 0
    assert result.after.null_counts["shipping_zone"] == 1
    assert result.affected_columns == (("amount", "amount"), ("shipping_zone", "shipping_zone"))
    assert result.findings == (
        Finding(FindingKind.MISSING, ("0002",)),
        Finding(FindingKind.ADDITIONAL, ("0007",)),
        Finding(FindingKind.CHANGED, ("0004",), ("amount", "amount"), "40", "41"),
        Finding(FindingKind.CHANGED, ("0005",), ("shipping_zone", "shipping_zone"), "North", ""),
    )


def test_composite_keys_preserve_identity_and_count_changed_record_once():
    before = checkpoint("id,line,amount,note\n0007,1,10,North\n7,1,11,West\n1,23,20,South\n12,3,30,East\n")
    after = checkpoint("id,line,amount,note\n0007,1,10.00, North\n7,1,11,West\n1,23,20,South\n12,3,30,East\n")
    result = compare_checkpoints(before, after, ("id", "line"))
    assert result.counts == RecordCounts(0, 0, 4, 1, 3)
    assert result.findings == (
        Finding(FindingKind.CHANGED, ("0007", "1"), ("amount", "amount"), "10", "10.00"),
        Finding(FindingKind.CHANGED, ("0007", "1"), ("note", "note"), "North", " North"),
    )


def test_key_differences_are_exact_and_literals_are_valid():
    before = checkpoint("id,note\n0007,A\nCase,B\nNULL,C\nNA,D\nNaN,E\n 9,F\n")
    after = checkpoint("id,note\n7,A\ncase,B\nNULL,C\nNA,D\nNaN,E\n9,F\n")
    result = compare_checkpoints(before, after, "id")
    assert result.counts == RecordCounts(3, 3, 3, 0, 3)
    assert [finding.key for finding in result.findings] == [
        ("0007",), ("Case",), (" 9",), ("7",), ("case",), ("9",)
    ]


def test_empty_values_and_literal_text_compare_exactly():
    before = checkpoint("id,note\n1,\n2,NULL\n3,NA\n4,NaN\n5, \n")
    after = checkpoint("id,note\n1,\"\"\n2,\n3,NA\n4,nan\n5,\n")
    result = compare_checkpoints(before, after, "id")
    assert result.counts == RecordCounts(0, 0, 5, 3, 2)
    assert [(finding.before, finding.after) for finding in result.findings] == [
        ("NULL", ""), ("NaN", "nan"), (" ", "")
    ]


def test_blank_and_duplicate_composite_keys_block_and_keep_summaries():
    before = checkpoint("id,line,note\n0007,1,A\n0007,1,B\n0007,2,C\n,2,D\n8, ,E\n")
    after = checkpoint("id,line,zone\n0007,1,N\n8,2,S\n")
    result = compare_checkpoints(before, after, ("id", "line"), confirm_schema=True)
    assert result.status == ComparisonStatus.BLOCKED
    assert result.counts is None
    assert result.findings == ()
    assert result.removed_columns == ("note",)
    assert result.added_columns == ("zone",)
    assert result.before.row_count == 5
    assert result.before.null_counts["id"] == 1
    assert result.before_keys.blank_row_count == 2
    assert result.before_keys.blank_row_examples == (4, 5)
    assert result.before_keys.duplicate_key_count == 1
    assert result.before_keys.duplicate_row_count == 2
    assert result.before_keys.duplicate_key_examples == (("0007", "1"),)
    assert result.after_keys.duplicate_key_count == 0


@pytest.mark.parametrize("selection", [(), ("id", "id"), (" ",)])
def test_business_keys_are_mandatory_and_distinct(selection):
    data = checkpoint("id,zone\n01,A\n")
    result = compare_checkpoints(data, data, selection)
    assert result.status == ComparisonStatus.BLOCKED
    assert result.counts is None
    assert "business-key columns" in result.issues[0]


def test_missing_key_column_blocks_and_validates_the_other_side():
    before = checkpoint("id,note\n1,A\n1,B\n")
    after = checkpoint("other,note\n1,A\n")
    result = compare_checkpoints(before, after, "id")
    assert result.status == ComparisonStatus.BLOCKED
    assert result.before_keys.duplicate_key_count == 1
    assert result.after_keys.missing_columns == ("id",)
    assert result.after_keys.duplicate_key_count is None


def test_schema_mismatch_requires_confirmation_and_discloses_exclusions():
    before = checkpoint("id,amount,old\n1,10,A\n2,20,B\n")
    after = checkpoint("id,amount,new\n1,10,C\n2,21,D\n")
    paused = compare_checkpoints(before, after, "id")
    assert paused.status == ComparisonStatus.AWAITING_CONFIRMATION
    assert paused.counts is None and not paused.findings
    assert paused.removed_columns == ("old",)
    assert paused.added_columns == ("new",)
    approved = compare_checkpoints(before, after, "id", confirm_schema=True)
    assert approved.status == ComparisonStatus.INCOMPLETE
    assert approved.counts == RecordCounts(0, 0, 2, 1, 1)
    assert approved.unmatched_before == ("old",)
    assert approved.unmatched_after == ("new",)
    assert approved.affected_columns == (("amount", "amount"),)


def test_manual_mapping_can_rename_key_and_value_with_confirmation():
    before = checkpoint("id,amount\n0007,10\n")
    after = checkpoint("order_id,total\n0007,11\n")
    mapping = {"id": "order_id", "amount": "total"}
    paused = compare_checkpoints(before, after, "id", column_mapping=mapping)
    assert paused.status == ComparisonStatus.AWAITING_CONFIRMATION
    result = compare_checkpoints(before, after, "id", column_mapping=mapping, confirm_schema=True)
    assert result.status == ComparisonStatus.COMPLETED
    assert result.removed_columns == ("id", "amount")
    assert result.added_columns == ("order_id", "total")
    assert result.after_keys.columns == ("order_id",)
    assert result.findings == (Finding(FindingKind.CHANGED, ("0007",), ("amount", "total"), "10", "11"),)


def test_nonidentity_mapping_with_same_headers_also_requires_confirmation():
    before = checkpoint("id,old,new\n1,A,B\n")
    after = checkpoint("id,old,new\n1,B,A\n")
    mapping = {"old": "new", "new": "old"}
    result = compare_checkpoints(before, after, "id", column_mapping=mapping)
    assert result.status == ComparisonStatus.AWAITING_CONFIRMATION
    result = compare_checkpoints(before, after, "id", column_mapping=mapping, confirm_schema=True)
    assert result.counts == RecordCounts(0, 0, 1, 0, 1)


@pytest.mark.parametrize("mapping", [{"amount": "unknown"}, {"unknown": "total"}, {"amount": "total", "note": "total"}])
def test_invalid_mappings_block_even_when_confirmed(mapping):
    before = checkpoint("id,amount,note\n1,10,A\n")
    after = checkpoint("id,total\n1,11\n")
    result = compare_checkpoints(before, after, "id", column_mapping=mapping, confirm_schema=True)
    assert result.status == ComparisonStatus.BLOCKED
    assert result.counts is None
    assert result.issues[0].startswith("Incompatible mapping")
    assert result.before_keys.duplicate_key_count == 0


def test_presence_only_does_not_claim_rows_were_unchanged():
    before = checkpoint("id,amount\n1,10\n2,20\n")
    after = checkpoint("id,note\n2,A\n3,B\n")
    result = compare_checkpoints(before, after, "id", confirm_schema=True)
    assert result.status == ComparisonStatus.PRESENCE_ONLY
    assert result.counts == RecordCounts(1, 1, 1, None, None)
    assert result.findings == (Finding(FindingKind.MISSING, ("1",)), Finding(FindingKind.ADDITIONAL, ("3",)))


def test_empty_datasets_and_empty_to_nonempty():
    empty = checkpoint("id,note\n")
    full = checkpoint("id,note\n0007,A\n")
    assert compare_checkpoints(empty, empty, "id").counts == RecordCounts(0, 0, 0, 0, 0)
    assert compare_checkpoints(empty, full, "id").counts == RecordCounts(0, 1, 0, 0, 0)
    assert compare_checkpoints(full, empty, "id").counts == RecordCounts(1, 0, 0, 0, 0)


@pytest.mark.parametrize("limits", [PairLimits(max_bytes=1), PairLimits(max_cells=3)])
def test_pair_budgets_block_but_keep_safe_summaries(limits):
    data = checkpoint("id,note\n1,A\n")
    result = compare_checkpoints(data, data, "id", limits=limits)
    assert result.status == ComparisonStatus.BLOCKED
    assert result.counts is None
    assert result.before.row_count == result.after.row_count == 1
    assert "exceeds" in result.issues[0]


@pytest.mark.parametrize("limit", [0, 1, 3, 4])
def test_detail_cap_keeps_exact_counts_and_affected_columns(orders, limit):
    result = compare_checkpoints(*orders, "order_id", limits=PairLimits(max_findings=limit))
    assert result.status == ComparisonStatus.COMPLETED
    assert result.counts == RecordCounts(1, 1, 5, 2, 3)
    assert result.affected_columns == (("amount", "amount"), ("shipping_zone", "shipping_zone"))
    assert len(result.findings) == limit
    assert result.omitted_findings == 4 - limit


def test_invalid_key_examples_are_bounded_without_losing_counts():
    data = checkpoint("id,note\n,A\n ,B\n1,C\n1,D\n2,E\n2,F\n")
    result = compare_checkpoints(data, data, "id", limits=PairLimits(max_key_examples=1))
    assert result.before_keys.blank_row_count == 2
    assert result.before_keys.blank_row_examples == (1,)
    assert result.before_keys.duplicate_key_count == 2
    assert result.before_keys.duplicate_row_count == 4
    assert result.before_keys.duplicate_key_examples == (("1",),)


def test_incomplete_composite_mapping_never_reuses_later_key_component():
    before = checkpoint("line,note\n1,A\n")
    after = checkpoint("id,note\n1,A\n")
    result = compare_checkpoints(before, after, ("id", "line"), column_mapping={"line": "id"})
    assert result.status == ComparisonStatus.BLOCKED
    assert result.before_keys.missing_columns == ("id",)
    assert result.after_keys.missing_columns == ("id",)
    assert result.after_keys.blank_row_count is None
    assert result.counts is None


def test_negative_detail_limit_is_rejected():
    with pytest.raises(ValueError, match="nonnegative"):
        PairLimits(max_findings=-1)


def test_invalid_mapping_does_not_hide_later_duplicate_keys():
    before = checkpoint("id,note\n1,A\n")
    after = checkpoint("id,note\n1,A\n1,B\n")
    result = compare_checkpoints(
        before, after, "id", column_mapping={"unknown": "id"}, confirm_schema=True
    )
    assert result.status == ComparisonStatus.BLOCKED
    assert result.issues[0].startswith("Incompatible mapping")
    assert result.after_keys.missing_columns == ()
    assert result.after_keys.duplicate_key_count == 1
    assert result.after_keys.duplicate_row_count == 2
    assert result.counts is None


@pytest.mark.parametrize("field", ["max_bytes", "max_cells", "max_findings", "max_key_examples"])
@pytest.mark.parametrize("value", [True, False, float("nan"), float("inf"), 1.0, 1.5, "1", None])
def test_pair_limits_reject_nonintegers_in_every_field(field, value):
    with pytest.raises(ValueError, match="Pair limits must be integers"):
        PairLimits(**{field: value})


@pytest.mark.parametrize("field", ["max_bytes", "max_cells", "max_findings", "max_key_examples"])
def test_pair_limit_zero_and_one_are_valid_but_negative_is_rejected(field):
    assert getattr(PairLimits(**{field: 0}), field) == 0
    assert getattr(PairLimits(**{field: 1}), field) == 1
    with pytest.raises(ValueError, match="Pair limits must be nonnegative"):
        PairLimits(**{field: -1})


@pytest.mark.parametrize("confirmation", ["false", "true", 0, 1, None])
def test_direct_pair_rejects_nonboolean_schema_confirmation(confirmation):
    before = checkpoint("id,amount\n1,10\n")
    after = checkpoint("id,amount,zone\n1,11,N\n")
    with pytest.raises(ValueError, match="Schema confirmation must be True or False"):
        compare_checkpoints(before, after, "id", confirm_schema=confirmation)
