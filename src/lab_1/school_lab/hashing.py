import hashlib
import json
from dataclasses import asdict

from .models import Submission


def stable_hash(value: object) -> str:
    canonical = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def submission_hash(submission: Submission) -> str:
    return stable_hash(asdict(submission))
