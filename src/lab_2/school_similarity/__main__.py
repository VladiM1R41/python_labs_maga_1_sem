import argparse
import json
from dataclasses import asdict
from pathlib import Path

from school_lab.errors import SubmissionError

from .application import compare_corpus
from .config import load_configs
from .corpus import load_documents
from .service import SimilarityService


def main() -> None:
    parser = argparse.ArgumentParser(description="Анализ сходства учебных сдач")
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data", type=Path, default=Path("data/lab_2"))
    common.add_argument("--config", type=Path)
    common.add_argument("--output", type=Path, default=Path("lab_2_info/results"))
    commands.add_parser("compare", parents=[common])
    top = commands.add_parser("top-k", parents=[common])
    top.add_argument("--id", required=True)
    top.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    try:
        configs = load_configs(args.data, args.config)
        if args.command == "compare":
            target = args.output / "comparisons.jsonl"
            count = compare_corpus(args.data, configs, target)
            print(f"{target}: {count}")
        else:
            docs = load_documents(args.data / "submissions.jsonl", configs)
            result = SimilarityService(docs).top_k(args.id, args.k)
            print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    except (OSError, ValueError, SubmissionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
