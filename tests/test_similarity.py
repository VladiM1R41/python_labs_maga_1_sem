import pytest

from school_lab.validation import parse_submission
from school_similarity.config import Config
from school_similarity.features import extract
from school_similarity.service import SimilarityService
from school_similarity.similarity import jaccard


@pytest.mark.parametrize("a,b,value", [
    (set(), set(), None), ({1}, set(), 0), ({1}, {2}, 0),
    ({1, 2}, {2, 3}, 1/3), ({1, 2}, {1, 2}, 1),
])
def test_jaccard(a, b, value):
    assert jaccard(a, b) == jaccard(b, a) == value
    assert value is None or 0 <= value <= 1


@pytest.mark.parametrize("left,right,expected,status", [
    ("x=1", "x=1", 1, "ok"),
    ("x=1", "# note\n\nx = 1 # trailing", 1, "ok"),
    ("x=1", "y=1", 0, "ok"),
    ("x=1", "print(False)", 0, "ok"),
    ("", "# blank", None, "insufficient_data"),
    ("x=1", "", 0, "ok"),
    ("def bad(", "x=1", None, "invalid_source"),
])
def test_pair(raw_submission, left, right, expected, status):
    docs = {key: extract(parse_submission({**raw_submission, "code": code,
            "student_id": key, "submission_id": key}), Config())
            for key, code in (("l", left), ("r", right))}
    pair = SimilarityService(docs, threshold=0.5).compare("l", "r")
    assert pair.status == status and pair.score == expected
    assert pair.review_required is (None if expected is None else expected >= 0.5)
    if expected == 1:
        assert pair.evidence[0].left.start_line == 1
        assert pair.evidence[0].right.start_line == len(right.splitlines())
    else:
        assert pair.evidence == ()
