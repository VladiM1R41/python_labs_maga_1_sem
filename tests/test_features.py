from dataclasses import replace

import pytest

from school_lab.validation import parse_submission
from school_similarity.config import Config
from school_similarity.features import extract


def test_positions_and_repeated_occurrences(raw_submission):
    row = replace(parse_submission(raw_submission), code="n = 1\nn = 1\n")
    doc = extract(row, Config())
    assert len(doc.positions) == 3
    assert doc.positions[(("NAME", "n"), ("OP", "="), ("NUMBER", "1"))] == (1, 1)
    assert set(doc.positions.values()) == {(1, 1), (1, 2)}


@pytest.mark.parametrize("body", ["", "  ", "# no code", "pass"])
def test_empty_features(raw_submission, body):
    doc = extract(parse_submission({**raw_submission, "code": body}), Config())
    assert not doc.positions and doc.error is None


@pytest.mark.parametrize("body", ["def broken(:", "a = 1\nreturn 1 +", "if True:\n42"])
def test_bad_code(raw_submission, body):
    doc = extract(parse_submission({**raw_submission, "code": body}), Config())
    assert doc.error and "line" in doc.error and not doc.positions


def test_no_bridge_or_renumbering(raw_submission):
    code = "x = 0\na = 1\nb = 2\ny = 3\na = 1\nb = 2\nz = 4"
    doc = extract(parse_submission({**raw_submission, "code": code}), Config(("a = 1\nb = 2",)))
    assert doc.template_ranges == ((2, 3), (5, 6))
    assert list(doc.positions.values()) == [(1, 1), (4, 4), (7, 7)]


def test_token_overlapping_template(raw_submission):
    code = 'x = """a\nb\nc"""\nz = 0'
    doc = extract(parse_submission({**raw_submission, "code": code}), Config(("b",)))
    assert list(doc.positions.values()) == [(4, 4)]
