from dataclasses import replace

from school_similarity.config import load_configs
from school_similarity.corpus import load_documents
from school_similarity.index import InvertedIndex
from school_similarity.service import SimilarityService


def test_index_matches_positive_candidates_and_ranking(data_dir):
    path = data_dir / "lab_2"
    docs = load_documents(path / "submissions.jsonl", load_configs(path))
    index = InvertedIndex(docs)
    full, fast = SimilarityService(docs), SimilarityService(docs, index)
    assert index.info.documents == 36
    for key, query in docs.items():
        expected = {d.submission_id for d in full.candidates(query)
                    if query.positions.keys() & d.positions.keys()}
        assert {d.submission_id for d in fast.candidates(query)} == expected
        baseline, result = full.top_k(key), fast.top_k(key)
        assert baseline.matches == result.matches
        assert baseline.comparisons == 17
        assert result.comparisons == len(expected)


def test_index_version(data_dir):
    path = data_dir / "lab_2"
    configs = load_configs(path)
    docs = load_documents(path / "submissions.jsonl", configs)
    original = InvertedIndex(docs).info
    assert InvertedIndex(dict(reversed(docs.items()))).info == original
    assert InvertedIndex(dict(list(docs.items())[1:])).info.version != original.version
    configs["vowels"] = replace(configs["vowels"], template_version="next")
    updated = load_documents(path / "submissions.jsonl", configs)
    assert InvertedIndex(updated).info.version != original.version
