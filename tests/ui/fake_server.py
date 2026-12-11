"""Site with a stub model for the browser checks. History goes to a temporary folder."""

import sys
import tempfile
from pathlib import Path

import uvicorn

from app import history, main

history.HISTORY_DIR = Path(tempfile.mkdtemp()) / "history"
_count = {"n": 0}


def _fake_rewrite(text, style, terms, model, on_progress=None, **kwargs):
    _count["n"] += 1
    return f"{text} Шаг {_count['n']}."


main.rewrite_text = _fake_rewrite
main.add_rewrite = lambda: {"rewrites": 0}

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8191
    uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="warning")
