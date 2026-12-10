"""Entry for the setup scripts: runs with any Python >= 3.11 before Kai's dependencies are installed."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "backend"))

from kai.setup import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
