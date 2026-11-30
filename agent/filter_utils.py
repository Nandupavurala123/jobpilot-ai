"""agent/filter_utils.py - small shared helpers (profile loading)."""
import json
from functools import lru_cache

import config


@lru_cache(maxsize=1)
def load_profile() -> dict:
    with open(config.PROFILE_PATH, encoding="utf-8") as fh:
        return json.load(fh)
