"""Vercel entrypoint. Vercel's Python runtime looks for a Flask instance named ``app`` in a
root ``index.py`` and routes every request to it as a single serverless function.

The backend modules use flat imports (``from config import ...``), so ``backend/`` is put
on the import path first. Other hosts use ``backend/wsgi.py`` via gunicorn instead.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

from app import create_app  # noqa: E402  (backend/app.py)

app = create_app()
