from io import BytesIO

import pytest

from pipeline_investigation.ingestion import CsvLimits, CsvValidationError, read_checkpoint


def test_bom_quoted_fields_and_text_are_preserved():
    source = BytesIO('\ufefforder_id,note,amount\r\n0007,"North, ""Annex""\r\nLevel 2", 10 \r\n'.encode())
    checkpoint = read_checkpoint("Orders", source)
    assert checkpoint.summary.columns == ("order_id", "note", "amount")
    assert checkpoint.rows == (("0007", 'North, "Annex"\r\nLevel 2', " 10 "),)
    assert checkpoint.summary.null_counts == {"order_id": 0, "note": 0, "amount": 0}
    assert not source.closed
    assert source.getvalue().startswith(b"\xef\xbb\xbf")


def test_header_only_is_empty():
    checkpoint = read_checkpoint("Orders", BytesIO(b"order_id,note\n"))
    assert checkpoint.summary.row_count == 0
    assert checkpoint.summary.null_counts == {"order_id": 0, "note": 0}
    assert checkpoint.rows == ()


def test_empty_and_null_like_text_remain_distinct():
    checkpoint = read_checkpoint("Orders", BytesIO(b"id,note\n1,\n2,NULL\n3,NA\n4,NaN\n5, \n6,\"\"\n"))
    assert [row[1] for row in checkpoint.rows] == ["", "NULL", "NA", "NaN", " ", ""]
    assert checkpoint.summary.null_counts == {"id": 0, "note": 2}


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"", "requires a header"),
        (b"\n", "requires a header"),
        (b"id,  \n", "nonblank"),
        (b"id,id\n", "duplicate names"),
        (b"id,note\n1\n", "has 1 fields"),
        (b"id,note\n1,2,3\n", "has 3 fields"),
        (b"id,note\n\n", "has 0 fields"),
        (b'id,note\n1,"unfinished\n', "malformed CSV"),
        (b'id,note\n1,"value"suffix\n', "malformed CSV"),
        (b'id,note\n1,val"ue\n', "malformed CSV quoting"),
        (b"id,note\n1,\xff\n", "must be UTF-8"),
        (b"id,note\n1,\x00\n", "NUL character"),
    ],
)
def test_invalid_csv_fails_with_checkpoint_context(payload, message):
    with pytest.raises(CsvValidationError, match=rf"^Orders: .*{message}"):
        read_checkpoint("Orders", BytesIO(payload))


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        (CsvLimits(max_bytes=3), "3-byte limit"),
        (CsvLimits(max_rows=1), "1-row limit"),
        (CsvLimits(max_columns=1), "1-column limit"),
        (CsvLimits(max_cells=3), "3-cell limit"),
        (CsvLimits(max_field_chars=3), "3 characters"),
    ],
)
def test_input_limits_reject_entire_checkpoint(limits, message):
    with pytest.raises(CsvValidationError, match=message):
        read_checkpoint("Orders", BytesIO(b"id,zone\n01,N\n02,S\n"), limits=limits)


def test_exact_limits_are_accepted():
    data = b"id,zone\n01,N\n02,S\n"
    limits = CsvLimits(max_bytes=len(data), max_rows=2, max_columns=2, max_cells=4, max_field_chars=4)
    checkpoint = read_checkpoint("Orders", BytesIO(data), limits=limits)
    assert checkpoint.summary.byte_count == len(data)
    assert checkpoint.summary.row_count == 2


def test_byte_limit_bounds_reading():
    source = BytesIO(b"id\n" + b"1\n" * 100)
    with pytest.raises(CsvValidationError, match="5-byte limit"):
        read_checkpoint("Orders", source, limits=CsvLimits(max_bytes=5))
    assert source.tell() == 6


def test_negative_csv_limit_is_rejected():
    with pytest.raises(ValueError, match="nonnegative"):
        CsvLimits(max_bytes=-1)


def test_interrupted_input_is_not_accepted_as_a_truncated_checkpoint():
    class InterruptedInput(BytesIO):
        def read(self, size=-1):
            if self.tell() == 0:
                return super().read(12)
            return None

    source = InterruptedInput(b"id,note\n1,A\n2,B\n")
    with pytest.raises(CsvValidationError, match="did not reach end of stream"):
        read_checkpoint("Orders", source)
    assert not source.closed


def test_field_beyond_parser_ceiling_reports_configured_limit():
    import csv

    source = BytesIO(b"id,note\n1," + b"A" * (csv.field_size_limit() + 1))
    with pytest.raises(CsvValidationError, match=r"exceeds 16384 characters"):
        read_checkpoint("Orders", source)


def test_read_failure_message_does_not_include_underlying_file_path():
    class UnreadableInput(BytesIO):
        def read(self, size=-1):
            raise OSError("synthetic-private-path")

    with pytest.raises(CsvValidationError, match="could not read the CSV input") as error:
        read_checkpoint("Orders", UnreadableInput())
    assert "synthetic-private-path" not in str(error.value)
    assert error.value.__suppress_context__


def test_checkpoint_repr_omits_source_rows():
    checkpoint = read_checkpoint("Orders", BytesIO(b"id,note\n1,synthetic-private-value\n"))
    assert checkpoint.rows == (("1", "synthetic-private-value"),)
    assert "synthetic-private-value" not in repr(checkpoint)


@pytest.mark.parametrize("field", ["max_bytes", "max_rows", "max_columns", "max_cells", "max_field_chars"])
@pytest.mark.parametrize("value", [True, False, float("nan"), float("inf"), 1.0, 1.5, "1", None])
def test_csv_limits_reject_nonintegers_in_every_field(field, value):
    with pytest.raises(ValueError, match="CSV limits must be integers"):
        CsvLimits(**{field: value})


@pytest.mark.parametrize("field", ["max_bytes", "max_rows", "max_columns", "max_cells", "max_field_chars"])
def test_csv_limit_zero_and_one_are_valid_but_negative_is_rejected(field):
    assert getattr(CsvLimits(**{field: 0}), field) == 0
    assert getattr(CsvLimits(**{field: 1}), field) == 1
    with pytest.raises(ValueError, match="CSV limits must be nonnegative"):
        CsvLimits(**{field: -1})
