import json
import platform
import sys

import pytest

from school_similarity.__main__ import main
from school_similarity.benchmark import benchmark, load_rows
from school_similarity.config import load_configs
from school_similarity.corpus import load_documents
from school_similarity.evaluation import evaluate
from school_similarity.service import SimilarityService


def test_benchmark_smoke(data_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(platform, "release", lambda: "11")
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(platform, "processor", lambda: "Intel64 Family 6 Model 42 Stepping 7, GenuineIntel")
    assert list(load_rows(20, 42)) == list(load_rows(20, 42))
    result = benchmark(load_configs(data_dir / "lab_2"), tmp_path, (24,), 1)
    env = result["environment"]
    assert set(env) == {"python", "os", "cpu", "pydantic"}
    assert env["python"] == platform.python_version()
    assert env["os"] == "Windows 11 x64"
    assert env["cpu"] == "Intel64 Family 6 Model 42"
    run = result["runs"][0]
    assert run["same_top_5"] and run["candidate_recall"] == 1
    assert run["full_scan"]["comparisons"] == 220
    for group in ("preparation", "build_index", "full_scan", "inverted_index"):
        assert run[group]["median_peak_bytes"] > 0
        assert run[group]["median_seconds"] > 0
    assert "top_k" in (tmp_path / "profile.txt").read_text(encoding="utf-8")


def test_cli(monkeypatch, tmp_path, data_dir, capsys):
    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["school_similarity", *args, "--output", str(tmp_path),
                                         "--data", str(data_dir / "lab_2")])
        main()
        return capsys.readouterr().out

    invoke("evaluate")
    threshold = json.loads((tmp_path / "evaluation.json").read_text(encoding="utf-8"))["threshold"]
    invoke("compare", "--threshold", str(threshold))
    pairs = (tmp_path / "comparisons.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(pairs) == 144 and json.loads(pairs[0])["review_required"]
    for method in ("inverted_index", "full_scan"):
        query = invoke("top-k", "--id", "lab2-001", "--method", method, "--k", "1")
        assert json.loads(query)["matches"][0]["right_id"] == "lab2-002"
    with pytest.raises(SystemExit) as exc:
        invoke("top-k", "--id", "missing")
    assert exc.value.code == 2


def test_added_template(data_dir):
    data = data_dir / "lab_2"
    path = data / "config_defense.json"
    before, after = load_configs(data), load_configs(data, path)
    first, second = evaluate(data, before), evaluate(data, after)
    assert first["report_version"] != second["report_version"]
    assert first["test"]["index"]["version"] != second["test"]["index"]["version"]
    pairs = [SimilarityService(load_documents(data / "submissions.jsonl", cfg),
                               threshold=first["threshold"]).compare("lab2-019", "lab2-031")
             for cfg in (before, after)]
    assert pairs[0].config_hash != pairs[1].config_hash
    assert pairs[0].review_required and not pairs[1].review_required
    assert (3, 3) in pairs[1].template_ranges["left"]


def test_diagnostic_template_false_alarm(raw_submission):
    from school_lab.validation import parse_submission
    from school_similarity.config import Config
    from school_similarity.features import extract

    template = "from typing import Iterable"
    for config, expected in [(Config(), True), (Config((template,)), False)]:
        docs = {}
        for key in ("x", "y"):
            code = f"{template}\n{key} = {key!r}\n"
            row = parse_submission({**raw_submission, "code": code,
                                    "submission_id": key, "student_id": key})
            docs[key] = extract(row, config)
        pair = SimilarityService(docs, threshold=.2).compare("x", "y")
        assert pair.review_required is expected
        assert pair.score == (.25 if expected else 0)


def test_independent_short_solutions(raw_submission):
    from school_lab.validation import parse_submission
    from school_similarity.config import Config
    from school_similarity.features import extract

    # По условию примера два автора независимо выразили одно стандартное действие.
    docs = {key: extract(parse_submission({**raw_submission, "code": "def absolute(x): return abs(x)",
                                          "submission_id": key, "student_id": key}), Config())
            for key in ("first", "second")}
    pair = SimilarityService(docs, threshold=.3).compare("first", "second")
    assert pair.score == 1 and pair.review_required
