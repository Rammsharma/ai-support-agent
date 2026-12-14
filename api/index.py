"""Vercel entry point. Vercel detects FastAPI, installs the package from pyproject.toml and
serves this ASGI `app` for every path, so FastAPI does all routing (UI at /, API under /v1,
OpenAPI docs at /docs). No rewrites are needed: a rewrite would change the path FastAPI sees.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from support_agent.api.app import create_app  # noqa: E402

app = create_app()
