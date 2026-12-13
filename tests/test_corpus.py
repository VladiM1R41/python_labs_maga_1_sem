import json
from contextlib import contextmanager
from pathlib import Path
from shutil import copytree

import pytest

from school_lab.memory_source import InMemorySource
from school_lab.sources import JSONLSource, SourceRecord
from school_similarity.application import compare_corpus
from school_similarity.config import Config, load_configs
from school_similarity.cache import FeatureCache
from school_similarity.corpus import Issue, load_documents, load_samples, stream
from school_similarity.service import SimilarityService


def test_stream_yields_before_reading_second_record(raw_submission):
    events = []

    class Source:
        @contextmanager
        def open(self):
            def records():
                yield SourceRecord(1, raw_submission)
                events.append("second")

            try:
                yield records()
            finally:
                events.append("closed")

    iterator = stream(Source(), {"assignment-01": Config()}, FeatureCache())
    assert next(iterator).positions and not events
    iterator.close()
    assert events == ["closed"]


def test_stream_errors_and_duplicates(raw_submission):
    source = InMemorySource([raw_submission, None, raw_submission,
                             {**raw_submission, "code": "changed"},
                             {**raw_submission, "submission_id": "next"}])
    iterator = stream(source, {"assignment-01": Config()}, FeatureCache())
    assert next(iterator).submission_id == "sub-001"
    assert [next(iterator).code for _ in range(3)] == ["schema_error", "duplicate", "conflict"]
    assert next(iterator).submission_id == "next"


def test_invalid_jsonl_and_strict_import(data_dir):
    configs = {"assignment-01": Config()}
    path = data_dir / "invalid_submissions.jsonl"
    rows = list(stream(JSONLSource(path), configs, FeatureCache()))
    assert all(isinstance(item, Issue) for item in rows)
    assert rows[0].code == "invalid_json" and rows[-1].line_no == 9
    with pytest.raises(ValueError):
        load_documents(path, configs)


def test_lab1_compatibility(data_dir):
    docs = load_documents(data_dir / "submissions.jsonl", {"assignment-01": Config()})
    result = SimilarityService(docs).top_k("sub-001")
    assert result.matches[0].right_id == "sub-002"
    assert not any(row.right_id == "sub-012" for row in result.matches)
    assert docs["sub-008"].error


def test_split_and_template_labels(data_dir):
    data = data_dir / "lab_2"
    docs = load_documents(data / "submissions.jsonl", load_configs(data))
    tune, test = load_samples(data, docs)
    assert len(docs) == 36 and not tune.documents.keys() & test.documents.keys()
    assert all(not d.error for d in docs.values())
    assert len(tune.pairs) == len(test.pairs) == 72
    for sample in tune, test:
        controls = [p for p in sample.pairs if p.template_only]
        assert len(controls) >= 3
        for p in controls:
            l, r = docs[p.left_id], docs[p.right_id]
            assert l.template_ranges and r.template_ranges
            assert l.positions.keys().isdisjoint(r.positions)


@pytest.mark.parametrize("damage", ["leak", "cycle", "reverse", "cross"])
def test_invalid_metadata(data_dir, tmp_path, damage):
    data = copytree(data_dir / "lab_2", tmp_path / "data")
    docs = load_documents(data / "submissions.jsonl", load_configs(data))
    path = data / {"leak": "splits.json", "cycle": "provenance.json"}.get(damage, "pairs.jsonl")
    if damage in ("leak", "cycle"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if damage == "leak":
            raw["tune"].append(raw["test"][0])
        else:
            raw[0]["parent_id"] = raw[1]["submission_id"]
        path.write_text(json.dumps(raw), encoding="utf-8")
    else:
        rows = path.read_text(encoding="utf-8").splitlines()
        pair = json.loads(rows[0])
        if damage == "reverse":
            pair["left_id"], pair["right_id"] = pair["right_id"], pair["left_id"]
        else:
            pair["right_id"] = "lab2-004"
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(pair) + "\n")
    with pytest.raises(ValueError):
        load_samples(data, docs)


def test_export_coordinates(data_dir, tmp_path: Path):
    data = data_dir / "lab_2"
    target = tmp_path / "pairs.jsonl"
    assert compare_corpus(data, load_configs(data), target) == 144
    sources = {}
    with JSONLSource(data / "submissions.jsonl").open() as records:
        for record in records:
            sources[record.raw["submission_id"]] = record.raw["code"].splitlines()
    for line in target.read_text(encoding="utf-8").splitlines():
        pair = json.loads(line)
        assert len(pair["evidence"]) <= 3
        for match in pair["evidence"]:
            for side in ("left", "right"):
                span = match[side]
                key = pair[side + "_id"]
                assert span["submission_id"] == key
                assert 1 <= span["start_line"] <= span["end_line"] <= len(sources[key])
                assert all(end < span["start_line"] or start > span["end_line"]
                           for start, end in pair["template_ranges"][side])
