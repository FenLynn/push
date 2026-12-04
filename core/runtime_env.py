"""Load the existing per-process .env without exporting secrets to workflow jobs."""
import os
import re
from pathlib import Path


def load_runtime_env(path=None):
    path = Path(path) if path is not None else Path(__file__).resolve().parent.parent / '.env'
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except FileNotFoundError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.removeprefix('export ').split('=', 1)
        key, value = key.strip(), value.strip()
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key) or key in os.environ:
            continue
        if value.startswith(('"', "'")):
            closing = value.rfind(value[0])
            if closing < 1:
                continue
            value = value[1:closing]
        else:
            value = re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
        os.environ[key] = value
