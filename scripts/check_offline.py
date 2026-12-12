"""Run the offline Python suite using the paired Core SDK checkout."""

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
    unittest.main(module=None, argv=["unittest", "discover", "-s", "tests", "-v"])
