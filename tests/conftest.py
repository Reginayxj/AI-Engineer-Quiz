"""Keep tests away from the caller's catalog, regardless of import order."""
import threading

import pytest

from keepstack import db
from keepstack.config import Config, config


@pytest.fixture(scope="module", autouse=True)
def isolated_catalog(tmp_path_factory):
    root = tmp_path_factory.mktemp("catalog")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("KEEPSTACK_DATA_DIR", str(root))
        patch.setenv("KEEPSTACK_AI_ENABLED", "false")
        # Exercise real OCR only in its dedicated upstream test.
        patch.setenv("KEEPSTACK_OCR_ENABLED", "false")
        # Config is imported by reference in several modules. Update the
        # existing object and isolate each thread's cached SQLite connection.
        for key, value in vars(Config()).items():
            patch.setattr(config, key, value)
        patch.setattr(db, "_local", threading.local())
        try:
            yield root
        finally:
            conn = getattr(db._local, "conn", None)
            if conn is not None:
                conn.close()
