"""Make the repo-root P0 package (octopus/fleet, PR #68) importable.

The Hub runs from fleet-kit/ (uvicorn app.main:app, demo.sh, CI's
`python -m pytest tests/`), so the repository root -- where octopus/ lives
-- is not on sys.path by default. In the Docker image octopus/ is copied
next to app/ (see Dockerfile), so the import already works there and this
does nothing. Nothing is vendored: there is one copy of the P0 rules.
"""
import sys
from pathlib import Path

try:
    import octopus.fleet  # noqa: F401
except ImportError:
    _root = Path(__file__).resolve().parents[2]
    if (_root / "octopus" / "fleet" / "__init__.py").is_file():
        sys.path.insert(0, str(_root))
