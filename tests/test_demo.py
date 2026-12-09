from pathlib import Path

from school_lab.demo import run_demo


def test_lab_demo(data_dir: Path) -> None:
    output = run_demo(data_dir)
    assert (output["accepted"], output["duplicate"], output["reports"]) == (12, 12, 24)
    assert isinstance(output["declaration_example"], dict)
    assert output["declaration_example"]["analyzer_id"] == "declaration"
    mixed = output["mixed_import"]
    assert isinstance(mixed, dict)
    assert mixed["accepted"] == ["sub-001", "sub-002"]
    assert mixed["duplicate"] == ["sub-001"]
    assert [(error["line_no"], error["code"]) for error in mixed["errors"]] == [
        (2, "invalid_json"), (4, "conflict"),
    ]
