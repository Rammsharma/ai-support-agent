"""Vercel entry point: the Python runtime serves the ASGI `app` exported here.

vercel.json rewrites every path to this function, so FastAPI handles all routing
(UI at /, API under /v1, OpenAPI docs at /docs).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from support_agent.api.app import create_app  # noqa: E402

app = create_app()
