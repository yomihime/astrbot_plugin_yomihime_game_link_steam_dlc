"""Run offline Python tests using the paired Core SDK checkout."""

import os
import runpy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    runpy.run_path("tests/conftest.py")
    sys.path.insert(0, str(ROOT / "tests"))
    args = sys.argv[1:] or ["discover", "-s", "tests", "-v"]
    unittest.main(module=None, argv=["unittest", *args])
