import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest

from school_lab.application import build_application
from school_lab.importing import import_source
from school_lab.memory_source import InMemorySource
from school_lab.sources import JSONLSource


@pytest.mark.parametrize("in_memory", [False, True])
def test_source_contract_and_substitution(
    in_memory: bool, data_dir: Path, raw_submission: dict[str, object],
) -> None:
    path = data_dir / "submissions.jsonl"
    expected = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    source = InMemorySource(expected) if in_memory else JSONLSource(path)
    with source.open() as records:
        loaded = list(records)
    assert [record.line_no for record in loaded] == list(range(1, 13))
    assert loaded[0].raw == raw_submission
    assert [record.raw for record in loaded] == expected
    assert all(record.error is None for record in loaded)
    app = build_application()
    result = import_source(source, app.adapter)
    assert len(result.accepted) == 12
    assert not result.errors


@pytest.mark.parametrize("exit_mode", ["normal", "early", "error"])
def test_file_is_closed_on_exit(exit_mode: str) -> None:
    handle = BytesIO(b"{}\n{}\n")
    source = JSONLSource(Path("capture.jsonl"))
    with patch.object(Path, "open", return_value=handle):
        if exit_mode == "error":
            with pytest.raises(RuntimeError, match="test failure"):
                with source.open() as records:
                    next(records)
                    raise RuntimeError("test failure")
        else:
            with source.open() as records:
                if exit_mode == "early":
                    next(records)
                else:
                    assert len(list(records)) == 2
    assert handle.closed


def test_memory_source_yields_independent_records(raw_submission: dict[str, object]) -> None:
    source = InMemorySource([raw_submission])
    with source.open() as records:
        raw = next(records).raw
        assert isinstance(raw, dict)
        raw["code"] = "changed"
    with source.open() as records:
        assert next(records).raw == raw_submission
