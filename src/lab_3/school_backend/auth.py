import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values

from school_lab.models import Submission


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: str
    role: Literal["student", "teacher"]
    assignments: tuple[str, ...] = ()

    def can_view(self, item: Submission) -> bool:
        if self.role == "student":
            return self.user_id == item.student_id
        return item.assignment_id in self.assignments


ACCOUNTS = {
    "STUDENT_1_TOKEN": Principal("student-001", "student"),
    "STUDENT_2_TOKEN": Principal("student-002", "student"),
    "TEACHER_1_TOKEN": Principal("teacher-001", "teacher", ("assignment-01", "squares")),
    "TEACHER_2_TOKEN": Principal("teacher-002", "teacher", ("vowels",)),
}


def load_principals(env_file: Path = Path(".env")) -> dict[str, Principal]:
    settings = dotenv_values(env_file, interpolate=False)
    principals = {}
    for name, account in ACCOUNTS.items():
        token = os.environ.get(name, settings.get(name))
        if not token or not token.isascii() or not token.isprintable() or " " in token:
            raise ValueError(f"Укажите {name} без пробелов в локальной конфигурации")
        if token in principals:
            raise ValueError("Для каждой учётной записи требуется отдельный токен")
        principals[token] = account
    return principals
