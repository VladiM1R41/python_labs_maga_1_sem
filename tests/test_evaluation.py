import json
from shutil import copytree

import pytest

from school_similarity.config import load_configs
from school_similarity.evaluation import choose_threshold, evaluate, metrics, retrieval_counts


def test_matrix_with_abstentions():
    rows = [(True, .8), (True, .5), (True, .1), (False, .6), (False, .2), (True, None)]
    m = metrics(rows, .5)
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (2, 1, 1, 1)
    assert m["precision"] == m["recall"] == m["f1"] == 2/3
    assert m["undefined_rate"] == 1/6 and m["positive_undefined"] == 1
    assert m["recall_all_positives"] == 0.5
    assert metrics([(False, None)], 0)["precision"] is None
    assert metrics([], 0)["f1"] is None
    assert metrics([(False, 0)], 0)["fp"] == 1


def test_threshold_and_tie_break():
    assert choose_threshold([(True, .7), (False, .2), (True, .9)]) == .7
    assert choose_threshold([(True, .9), (True, .1), (False, .5), (False, .4)]) == .9
    with pytest.raises(ValueError):
        choose_threshold([(True, None)])


def test_candidate_recall():
    assert retrieval_counts([], [])["candidate_recall"] is None
    counts = retrieval_counts(["a", "b"], ["b", "c"])
    assert counts["candidate_recall"] == .5 and counts["loss_percent"] == 50


def test_reproducible_evaluation(data_dir):
    data = data_dir / "lab_2"
    configs = load_configs(data)
    report = evaluate(data, configs)
    assert report == evaluate(data, configs)
    for name in "tune", "test":
        part = report[name]
        assert part["same_scores"] and part["same_top_5"]
        assert part["retrieval"]["candidate_recall"] == 1
        for method in ("full_scan", "inverted_index"):
            assert sum(part[method][key] for key in ("tp", "fp", "fn", "tn", "undefined")) == 72


def test_test_data_never_changes_threshold(data_dir, tmp_path):
    data = copytree(data_dir / "lab_2", tmp_path / "lab")
    configs = load_configs(data)
    original = evaluate(data, configs)
    path = data / "submissions.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for row in rows[3:12]:  # Только отложенные семейства f02, f03, f04.
        row["code"] = "# empty"
    rows[3]["code"] = "def syntax("
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    new = evaluate(data, configs)
    assert original["threshold"] == new["threshold"]
    assert original["tune"] == new["tune"]
    assert new["test"]["same_scores"]
    assert new["test"]["full_scan"]["undefined"] == 36
    assert new["test"]["inverted_index"]["undefined"] == 36
