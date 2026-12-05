import os
from pathlib import Path

DEFAULT_MODEL = "qwen/qwen4-35b-a3b"


def load_env():
    """Load an explicitly selected file without echoing, sourcing or copying it."""
    path = os.getenv("ENIGMA_ENV_FILE")
    if not path:
        return
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.isidentifier():
            os.environ.setdefault(key, value.strip().strip("'\""))
