import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]
# nothing a test does may reach a real library, share or key
_box = tempfile.mkdtemp(prefix="anv_test_")
os.environ.update(HOME=_box, TMPDIR=_box, STORE_DIR=_box + "/store", ARCHIVE_DIR=_box + "/share", LI_API_KEY="l" * 20, RISKDATA_API_KEY="r" * 20,
                  GROUPING_API_KEY="g" * 20)
for d in ("store", "share"):
    os.makedirs(f"{_box}/{d}", exist_ok=True)
tempfile.tempdir = _box
os.chdir(_box)

import fakerms  # noqa: E402,F401  (from here on requests answers from the made-up RMS)
import streamlit.testing.v1.element_tree as _et  # noqa: E402


def _indices(self):                                      # the test tool cannot read a single-choice button row by itself
    v = self.value
    v = [v] if isinstance(v, str) else list(v or [])
    o = [getattr(x, "content", x) for x in self.options]
    return [o.index(getattr(x, "content", x)) for x in v]


_et.ButtonGroup.indices = property(_indices)
