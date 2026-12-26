"""Evidence-based guidance and bounded lexical indicators for inert snippets."""

from dataclasses import dataclass
import re

from .investigation import InvestigationResult
from .models import ComparisonStatus, FindingKind, PairResult


MAX_CONTEXT_CHARS = 8_000
CONTEXT_LIMITATION = (
    "Indicators are text matches. They do not verify syntax, execution, or a cause of any difference."
)


@dataclass(frozen=True, slots=True)
class Suggestion:
    rule: str
    evidence: str
    possible_explanation: str
    next_step: str
    limitation: str = ""


@dataclass(frozen=True, slots=True)
class TransitionGuidance:
    before_position: int
    after_position: int
    suggestions: tuple[Suggestion, ...]


_COVERAGE = {
    ComparisonStatus.BLOCKED: (
        "The comparison is blocked; record counts were not calculated.",
        "Review the reported validation issues, fix keys or configuration, and rerun.",
    ),
    ComparisonStatus.AWAITING_CONFIRMATION: (
        "Record matching is waiting for a schema decision.",
        "Check the proposed key and column pairs. Approve them explicitly or revise the inputs.",
    ),
    ComparisonStatus.INCOMPLETE: (
        "Only the approved comparable columns were assessed.",
        "Check excluded fields and verify any renamed columns before assessing wider changes.",
    ),
    ComparisonStatus.PRESENCE_ONLY: (
        "Only key presence was assessed; field changes were not calculated.",
        "Identify and approve comparable non-key columns before drawing conclusions about values.",
    ),
}


def for_investigation(result: InvestigationResult) -> tuple[TransitionGuidance, ...]:
    """Build guidance only for adjacent observations, without retaining input values."""
    return tuple(
        TransitionGuidance(item.before_position, item.after_position, for_pair(item.comparison))
        for item in result.transitions
    )


def for_pair(pair: PairResult) -> tuple[Suggestion, ...]:
    suggestions = []
    if pair.status in _COVERAGE:
        evidence, step = _COVERAGE[pair.status]
        suggestions.append(Suggestion("coverage", evidence, "", step))

    if pair.added_columns or pair.removed_columns:
        suggestions.append(Suggestion(
            "schema",
            f"Headers differ: {len(pair.added_columns)} added and {len(pair.removed_columns)} removed.",
            "A renamed field, projection change, or different export schema could explain the header difference.",
            "Compare the declared output schemas and confirm any one-to-one mappings.",
            "A difference in headers does not establish a change in record values.",
        ))

    for side, keys in (("Earlier", pair.before_keys), ("Later", pair.after_keys)):
        if keys is None:
            continue
        if keys.missing_columns or keys.blank_row_count:
            evidence = (
                f"{side} checkpoint, unavailable key fields: {len(keys.missing_columns)}."
                if keys.missing_columns else
                f"{side} checkpoint, rows with blank key components: {keys.blank_row_count}."
            )
            suggestions.append(Suggestion(
                "invalid_keys", evidence, "",
                "Verify that every selected key component exists, is mapped correctly, and has a nonblank value.",
                "Record matching requires valid keys on both sides.",
            ))
        if keys.duplicate_key_count:
            suggestions.append(Suggestion(
                "duplicate_keys",
                f"{side} checkpoint: duplicate keys {keys.duplicate_key_count}, rows sharing those keys {keys.duplicate_row_count}.",
                "Repeated input records, a change in row grain, or join multiplication could produce repeated keys.",
                "Verify the expected row grain and key uniqueness. If a join is involved, inspect its cardinality.",
                "Duplicate keys alone do not establish how they were produced.",
            ))

    counts = pair.counts
    if counts is None:
        return tuple(suggestions)
    if counts.missing:
        suggestions.append(Suggestion(
            "missing_keys", f"Missing keys (earlier checkpoint only): {counts.missing}.",
            "A filter, join exclusion, omitted input, or change to key construction could explain missing keys.",
            "Trace a missing key through the stage. Check selection conditions and key construction.",
        ))
    if counts.additional:
        suggestions.append(Suggestion(
            "additional_keys", f"Additional keys (later checkpoint only): {counts.additional}.",
            "Appended inputs, a wider join, or a change to key construction could introduce additional keys.",
            "Trace an additional key to its input or join and verify whether it was expected.",
        ))
    if counts.changed:
        suggestions.append(Suggestion(
            "changed_values",
            f"Changed shared-key records: {counts.changed}. Affected field pairs: {len(pair.affected_columns)}.",
            "A changed calculation, lookup, cast, or text formatting could explain different values.",
            "Inspect earlier and later values and check the relevant expression or lookup for an affected field.",
            "Values are compared as exact CSV text, including formatting.",
        ))

    changed = [item for item in pair.findings if item.kind == FindingKind.CHANGED]
    became_empty = sum(item.after == "" and item.before not in (None, "") for item in changed)
    filled = sum(item.before == "" and item.after not in (None, "") for item in changed)
    if became_empty or filled:
        limitation = (
            "Counts use only details retained by the comparison engine. Saved history may keep fewer examples. "
            "An empty CSV field is distinct from literal NULL text."
        )
        if pair.omitted_findings:
            limitation += f" The engine omitted {pair.omitted_findings} finding details."
        suggestions.append(Suggestion(
            "empty_cells",
            f"Retained changed cells: {became_empty} became empty, {filled} became nonempty.",
            "An unmatched lookup, a default value, or a change in null handling could explain these changes.",
            "Check these field examples against the lookup matches and any missing-value rules.",
            limitation,
        ))
    return tuple(suggestions)


# Recognize ordinary comments and quoted literals before scanning tokens. An
# unterminated literal/comment consumes the rest of the snippet.
_SQL = re.compile(
    r"""--[^\r\n]*|/\*.*?(?:\*/|\Z)|'(?:''|[^'])*(?:'|\Z)|"(?:""|[^"])*(?:"|\Z)|"""
    r"""`(?:``|[^`])*(?:`|\Z)|\[[^\]]*(?:\]|\Z)|[A-Za-z_]\w*|[^\s]""",
    re.DOTALL,
)
_PYSPARK = re.compile(
    r"""\#[^\r\n]*|(?P<quote>'''|""" + '"""' + r"""|'|")(?:\\.|(?!(?P=quote)).)*(?:(?P=quote)|\Z)|"""
    r"""[A-Za-z_]\w*|[^\s]""",
    re.DOTALL,
)


def code_indicators(language: str, text: str) -> tuple[str, ...]:
    """Recognize operation-like tokens without parsing, evaluating, or running code."""
    if language not in ("SQL", "PySpark"):
        raise ValueError("Choose SQL or PySpark for the snippet.")
    if not isinstance(text, str) or len(text) > MAX_CONTEXT_CHARS:
        raise ValueError(f"Code context must be text of at most {MAX_CONTEXT_CHARS:,} characters.")

    lexer = _SQL if language == "SQL" else _PYSPARK
    tokens = tuple(match[0].lower() if match[0].isidentifier() or match[0] in (".", "(") else ""
                   for match in lexer.finditer(text))
    calls = {token for token, following in zip(tokens, tokens[1:]) if following == "("}
    if language == "SQL":
        keywords = set(tokens)
        phrases = set(zip(tokens, tokens[1:]))
        checks = (
            ("Joins", "join" in keywords),
            ("Filters", bool(keywords & {"where", "having", "qualify"})),
            ("Aggregations", ("group", "by") in phrases or bool(calls & {"sum", "count", "avg", "min", "max"})),
            ("Unions", "union" in keywords),
            ("Null handling", bool(calls & {"coalesce", "nullif", "ifnull", "nvl"}) or ("is", "null") in phrases
             or ("is", "not", "null") in set(zip(tokens, tokens[1:], tokens[2:]))),
        )
    else:
        methods = {name for dot, name, following in zip(tokens, tokens[1:], tokens[2:])
                   if dot == "." and following == "("}
        na_methods = {
            name for dot, na, separator, name, opening
            in zip(tokens, tokens[1:], tokens[2:], tokens[3:], tokens[4:])
            if (dot, na, separator, opening) == (".", "na", ".", "(")
        }
        checks = (
            ("Joins", "join" in methods),
            ("Filters", bool(methods & {"where", "filter"})),
            ("Aggregations", bool(methods & {"groupby", "agg", "rollup", "cube"})),
            ("Unions", bool(methods & {"union", "unionbyname", "unionall"})),
            ("Null handling", bool(calls & {"fillna", "dropna", "isnull", "isnotnull", "coalesce", "ifnull"}
                                   or na_methods & {"fill", "drop"})),
        )
    return tuple(label for label, present in checks if present)
