"""Вход дочернего процесса. Только доверенные анализаторы, сдача остаётся данными."""

import sys

from pydantic import TypeAdapter

from school_lab.reports import AnalysisReport

from .analysis import AnalysisInput, analyze


def main() -> None:
    request = TypeAdapter(AnalysisInput).validate_json(sys.stdin.buffer.read(), strict=True)
    report = analyze(request)
    sys.stdout.buffer.write(TypeAdapter(AnalysisReport).dump_json(report))


if __name__ == "__main__":
    main()
