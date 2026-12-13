from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter

from school_lab.errors import SubmissionError
from school_lab.importing import SubmissionSource
from school_lab.sources import JSONLSource, decode_json
from school_lab.validation import StrictInput, parse_submission

from .cache import FeatureCache
from .config import Config
from .models import Document
from .similarity import eligible


@dataclass(frozen=True)
class Issue:
    line_no: int
    code: str
    field: str
    message: str


def stream(source: SubmissionSource, configs: Mapping[str, Config],
           cache: FeatureCache) -> Iterator[Document | Issue]:
    seen: dict[str, str] = {}
    with source.open() as records:
        for record in records:
            try:
                if record.error:
                    raise record.error
                item = parse_submission(record.raw)
                if item.assignment_id not in configs:
                    raise SubmissionError("schema_error", "assignment_id", "Неизвестное задание")
                doc = cache.prepare(item, configs[item.assignment_id])
                previous = seen.get(doc.submission_id)
                if previous is None:
                    seen[doc.submission_id] = doc.content_hash
                    yield doc
                elif previous == doc.content_hash:
                    yield Issue(record.line_no, "duplicate", "submission_id", "Повтор сдачи")
                else:
                    raise SubmissionError("conflict", "submission_id", "Другие данные под тем же ID")
            except SubmissionError as exc:
                yield Issue(record.line_no, **exc.to_dict())


def load_documents(path: Path, configs: Mapping[str, Config]) -> dict[str, Document]:
    documents = {}
    issues = []
    for item in stream(JSONLSource(path), configs, FeatureCache()):
        if isinstance(item, Issue):
            issues.append(item)
        else:
            documents[item.submission_id] = item
    if issues:
        raise ValueError(f"Ошибки корпуса {path.name}: {issues}")
    return documents


class Origin(StrictInput):
    submission_id: str
    assignment_id: str
    family_id: str = Field(min_length=1)
    parent_id: str | None
    transformation: str = Field(min_length=1)
    origin: str = Field(min_length=1)


class Label(StrictInput):
    left_id: str
    right_id: str
    assignment_id: str
    derivation_relation: bool
    template_only: bool


class Split(StrictInput):
    seed: int
    tune: list[str]
    test: list[str]


@dataclass(frozen=True)
class Sample:
    documents: dict[str, Document]
    pairs: list[Label]


def _validate_origins(docs: Mapping[str, Document], origins: dict[str, Origin]) -> None:
    if docs.keys() != origins.keys():
        raise ValueError("Не для каждой сдачи указано происхождение")
    roots = set()
    for key, row in origins.items():
        if row.assignment_id != docs[key].assignment_id:
            raise ValueError(f"Неверное задание у {key}")
        if row.parent_id is None:
            if row.family_id in roots:
                raise ValueError("У семейства несколько исходных решений")
            roots.add(row.family_id)
        visited = {key}
        while row.parent_id is not None:
            parent = origins.get(row.parent_id)
            if not parent or (parent.assignment_id, parent.family_id) != (row.assignment_id, row.family_id):
                raise ValueError(f"Некорректный родитель у {key}")
            if parent.submission_id in visited:
                raise ValueError(f"Цикл в происхождении {key}")
            visited.add(parent.submission_id)
            row = parent


def load_samples(data: Path, docs: Mapping[str, Document]) -> tuple[Sample, Sample]:
    raw = decode_json((data / "provenance.json").read_text(encoding="utf-8"))
    rows = TypeAdapter(list[Origin]).validate_python(raw)
    origins = {row.submission_id: row for row in rows}
    if len(origins) != len(rows) or len(docs) < 30:
        raise ValueError("Повтор ID в разметке или меньше 30 сдач")
    _validate_origins(docs, origins)
    split = Split.model_validate(decode_json((data / "splits.json").read_text(encoding="utf-8")))
    families = split.tune + split.test
    if len(set(families)) != len(families) or set(families) != {r.family_id for r in rows}:
        raise ValueError("Пересечение, повтор или пропуск семейств")
    samples = [Sample({k: v for k, v in docs.items() if origins[k].family_id in part}, [])
               for part in (split.tune, split.test)]
    seen = set()
    with JSONLSource(data / "pairs.jsonl").open() as records:
        for record in records:
            if record.error:
                raise ValueError(f"Повреждённая пара в строке {record.line_no}")
            pair = Label.model_validate(record.raw)
            a, b = pair.left_id, pair.right_id
            key = tuple(sorted((a, b)))
            sample = next((s for s in samples if a in s.documents and b in s.documents), None)
            if sample is None or key in seen or not eligible(docs[a], docs[b]):
                raise ValueError(f"Недопустимая пара {key}")
            related = origins[a].family_id == origins[b].family_id
            if (pair.assignment_id != docs[a].assignment_id or pair.derivation_relation != related
                    or (pair.template_only and related)):
                raise ValueError(f"Неверная разметка {key}")
            seen.add(key)
            sample.pairs.append(pair)
    if len(seen) < 40 or sum(p.template_only for s in samples for p in s.pairs) < 5:
        raise ValueError("Недостаточно размеченных пар или пар с шаблоном")
    for sample in samples:
        expected = sum(eligible(a, b) for a, b in combinations(sample.documents.values(), 2))
        if len(sample.pairs) != expected or {p.derivation_relation for p in sample.pairs} != {True, False}:
            raise ValueError("Неполная разметка или отсутствует один из классов")
    return samples[0], samples[1]
