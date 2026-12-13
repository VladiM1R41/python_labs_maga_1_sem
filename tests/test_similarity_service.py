import pytest

from school_lab.validation import parse_submission
from school_similarity.config import Config
from school_similarity.features import extract
from school_similarity.service import SimilarityService


@pytest.fixture
def service(raw_submission):
    def make(key, **kwargs):
        raw = {**raw_submission, "submission_id": key, "student_id": key, **kwargs}
        return extract(parse_submission(raw), Config())

    docs = [make("a"), make("c"), make("b"), make("new", student_id="a"),
            make("other", assignment_id="other"), make("bad", code="x="),
            make("zero", code="pass")]
    return SimilarityService({doc.submission_id: doc for doc in docs})


def test_top_k_filters_and_order(service):
    result = service.top_k("a")
    assert [row.right_id for row in result.matches] == ["b", "c"]
    assert result.comparisons == 4 and result.undefined == 1
    assert service.top_k("a", 1).matches == result.matches[:1]
    assert not service.top_k("other").matches
    assert not service.top_k("zero").matches


@pytest.mark.parametrize("key", ["a", "new", "other", "missing"])
def test_invalid_pair(service, key):
    with pytest.raises(ValueError):
        service.compare("a", key)


@pytest.mark.parametrize("key,k", [("missing", 1), ("a", 0), ("a", True), ("bad", 1)])
def test_invalid_query(service, key, k):
    with pytest.raises(ValueError):
        service.top_k(key, k)
