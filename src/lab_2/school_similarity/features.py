import ast
import io
import tokenize
from collections import deque
from types import MappingProxyType

from school_lab.analyzers import template_ranges
from school_lab.hashing import submission_hash
from school_lab.models import Submission

from .config import Config
from .models import Document, Gram, Span

_SKIP = frozenset({
    tokenize.COMMENT, tokenize.ENCODING, tokenize.ENDMARKER, tokenize.NL,
    tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
})


def _positions(code: str, excluded: set[int], n: int) -> dict[Gram, Span]:
    ast.parse(code)
    positions = {}
    window: deque[tokenize.TokenInfo] = deque(maxlen=n)
    for token in tokenize.generate_tokens(io.StringIO(code).readline):
        if token.type in _SKIP:
            continue
        if token.type == tokenize.ERRORTOKEN:
            raise SyntaxError(f"Недопустимый токен в строке {token.start[0]}")
        window.append(token)
        if len(window) < n:
            continue
        start, end = window[0].start[0], window[-1].end[0]
        # Даже если шаблон состоял из комментариев, через него нельзя склеивать окна.
        if excluded and any(line in excluded for line in range(start, end + 1)):
            continue
        gram = tuple((tokenize.tok_name[t.type], t.string) for t in window)
        positions.setdefault(gram, (start, end))
    return positions


def extract(submission: Submission, config: Config, content_hash: str | None = None) -> Document:
    code = submission.code.replace("\r\n", "\n").replace("\r", "\n")
    ranges = tuple(sorted({span for template in config.templates
                           for span in template_ranges(code, template)}))
    excluded = {i for start, end in ranges for i in range(start, end + 1)}
    error = None
    try:
        positions = _positions(code, excluded, config.n)
    except (SyntaxError, tokenize.TokenError, RecursionError) as exc:
        error = f"Некорректный Python: {exc}"
        positions = {}
    return Document(
        submission.submission_id, submission.student_id, submission.assignment_id,
        content_hash or submission_hash(submission), config.digest, config.analyzer_version,
        MappingProxyType(positions), ranges, error,
    )
