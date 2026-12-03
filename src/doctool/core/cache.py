import hashlib
import json
from dataclasses import asdict

from doctool import __version__


def file_hash(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def cache_key(source_hash, options, config):
    values = asdict(options)
    values.pop("force")
    return hashlib.sha256(json.dumps([source_hash, __version__, values, config],
                                     sort_keys=True, default=str).encode()).hexdigest()
