from dataclasses import asdict, dataclass
from functools import cached_property
from pathlib import Path

from pydantic import Field

from school_lab.application import load_assignments
from school_lab.hashing import stable_hash
from school_lab.sources import decode_json
from school_lab.validation import StrictInput


class Settings(StrictInput):
    template_version: str = Field(min_length=1)
    extra_templates: dict[str, list[str]] = Field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    templates: tuple[str, ...] = ()
    template_version: str = "1"
    analyzer_version: str = "token-jaccard-1"
    n: int = 3

    @cached_property
    def digest(self) -> str:
        return stable_hash(asdict(self))


def load_configs(data: Path, config_path: Path | None = None) -> dict[str, Config]:
    assignments = load_assignments(data / "assignments.json")
    path = config_path or data / "config.json"
    settings = Settings.model_validate(decode_json(path.read_text(encoding="utf-8")))
    if settings.extra_templates.keys() - assignments.keys():
        raise ValueError("Шаблон относится к неизвестному заданию")
    configs = {}
    for key, assignment in assignments.items():
        extra = settings.extra_templates.get(key, [])
        if any(not template.strip() for template in extra):
            raise ValueError("Пустой дополнительный шаблон")
        templates = (assignment.allowed_template, *extra)
        configs[key] = Config(templates, settings.template_version)
    return configs
