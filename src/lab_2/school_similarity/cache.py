from school_lab.hashing import submission_hash
from school_lab.models import Submission

from .config import Config
from .features import extract
from .models import Document


class FeatureCache:
    """Кеш одного запуска. В нём остаются признаки, без исходных текстов."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], Document] = {}

    def prepare(self, submission: Submission, config: Config) -> Document:
        digest = submission_hash(submission)
        key = (digest, config.digest)
        if key not in self._entries:
            self._entries[key] = extract(submission, config, digest)
        return self._entries[key]
