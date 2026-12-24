"""Tests never touch the real data folder of the user.

Importing this package points Listlark at a throw-away folder; `tests.support.DataDirCase` then gives every test an
empty one of its own. Run them from the repository root:

    python3 -m unittest discover -s tests -t .
"""

import atexit
import os
import shutil
import tempfile

_FALLBACK = tempfile.mkdtemp(prefix="listlark-tests-")
os.environ["LISTLARK_DATA_DIR"] = _FALLBACK
atexit.register(shutil.rmtree, _FALLBACK, ignore_errors=True)
# Nor do they depend on how this computer goes out to the Internet, or on its notices being switched off
os.environ["no_proxy"] = os.environ["NO_PROXY"] = "*"
os.environ.pop("LISTLARK_NOTIFICATIONS", None)
