from dataclasses import replace

from school_lab.validation import parse_submission
from school_similarity.cache import FeatureCache
from school_similarity.config import Config


def test_cache_key_includes_submission_and_config(raw_submission):
    row = parse_submission(raw_submission)
    cache = FeatureCache()
    config = Config()
    original = cache.prepare(row, config)
    assert cache.prepare(row, config) is original
    assert cache.prepare(replace(row, code="a=3"), config) is not original
    for changed in (Config(("from typing import Iterable",)),
                    replace(config, template_version="2"), replace(config, analyzer_version="2")):
        new = cache.prepare(row, changed)
        assert new.config_hash != original.config_hash
        assert new is not original
