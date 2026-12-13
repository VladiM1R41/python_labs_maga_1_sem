import argparse
import json
from dataclasses import asdict
from pathlib import Path

from school_lab.errors import SubmissionError

from .application import compare_corpus, write_json
from .benchmark import benchmark
from .config import load_configs
from .corpus import load_documents
from .evaluation import evaluate
from .index import InvertedIndex
from .service import SimilarityService


def main() -> None:
    parser = argparse.ArgumentParser(description="Анализ сходства учебных сдач")
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data", type=Path, default=Path("data/lab_2"))
    common.add_argument("--config", type=Path)
    common.add_argument("--output", type=Path, help="Каталог для сохранения результатов")
    compare = commands.add_parser("compare", parents=[common])
    compare.add_argument("--threshold", type=float)
    commands.add_parser("evaluate", parents=[common])
    commands.add_parser("benchmark", parents=[common])
    top = commands.add_parser("top-k", parents=[common])
    top.add_argument("--id", required=True)
    top.add_argument("--k", type=int, default=5)
    top.add_argument("--threshold", type=float)
    top.add_argument("--method", choices=("full_scan", "inverted_index"), default="full_scan")
    args = parser.parse_args()
    output = args.output or Path("lab_2_info/results")
    try:
        configs = load_configs(args.data, args.config)
        if args.command == "compare":
            target = output / "comparisons.jsonl"
            count = compare_corpus(args.data, configs, target, args.threshold)
            print(f"{target}: {count}")
        elif args.command == "top-k":
            docs = load_documents(args.data / "submissions.jsonl", configs)
            index = InvertedIndex(docs) if args.method == "inverted_index" else None
            result = SimilarityService(docs, index, args.threshold).top_k(args.id, args.k)
            if args.output:
                write_json(output / "top_k.json", asdict(result))
            print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
        elif args.command == "evaluate":
            report = evaluate(args.data, configs)
            write_json(output / "evaluation.json", report)
            print(f"threshold={report['threshold']}, report_version={report['report_version']}")
        else:
            measurements = benchmark(configs, output)
            write_json(output / "benchmark.json", measurements)
            for run in measurements["runs"]:
                print(f"{run['size']}: speedup={run['speedup']:.3f}, recall={run['candidate_recall']}")
    except (OSError, ValueError, SubmissionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
