"""Prompt／評測回歸檢查：禁止讀 dotenv、連 DB 或執行需模型下載的測試。"""
from __future__ import annotations

import ast
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    files = [p for folder in ("backend/app", "backend/scripts", "backend/tests", "experiments")
             for p in (PROJECT_ROOT / folder).rglob("*.py")]
    for path in files:
        source = path.read_text(encoding="utf-8")
        ast.parse(source, filename=str(path))
        assert len(source.splitlines()) < 300, path
    print(f"AST / all {len(files)} project Python files <300 lines: PASS", flush=True)
    sys.path.insert(0, str(PROJECT_ROOT / "backend"))
    import app.config as config
    import pytest

    with tempfile.TemporaryDirectory(prefix="wp3-tests-") as temp:
        config.ENV_FILE = Path(temp) / "absent-dotenv"
        config._read_dotenv_map = lambda: {}
        config.get_settings.cache_clear()
        config.get_settings = lambda: config.Settings(_env_file=None, log_dir=temp)
        import app.db.session as session
        def no_database(*_, **__):
            raise AssertionError("Unit checks must not connect to a database")
        session.get_engine = session.get_session_factory = no_database
        os.chdir(PROJECT_ROOT)
        return pytest.main([
            "--noconftest", "-q", "backend/tests/test_stage2_unit.py",
            "backend/tests/test_stage3_vision.py", "backend/tests/test_wp1_unit.py",
            "backend/tests/test_wp3_eval_unit.py", "backend/tests/test_wp3_runtime_unit.py",
            "backend/tests/test_stage11_proposal.py",
            "-k", "not real_tless and not service_inspection_db_roundtrip "
                  "and not confirmation_api_and_report and not sync_eval_tasks_db",
        ])


if __name__ == "__main__":
    raise SystemExit(main())
