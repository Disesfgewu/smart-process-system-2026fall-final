"""WP1 沙盒驗證：AST、行數、分層與無 DB／無 dotenv／無模型下載的回歸測試。"""
from __future__ import annotations

import ast
import os
import re
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def main() -> int:
    files = [p for folder in ("app", "scripts", "tests") for p in (BACKEND / folder).rglob("*.py")]
    for path in files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        assert len(source.splitlines()) < 300, path
        if path.is_relative_to(BACKEND / "app/vision"):
            for node in ast.walk(tree):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                assert not any(n.startswith(("app.db", "app.api", "app.services")) for n in names), path
        if not path.is_relative_to(BACKEND / "tests"):
            assert not re.search(r"\.backward\s*\(|torch\.optim\b|optimizer\.step\s*\(", source), path
    assert len((BACKEND / "scripts/recompute_tight_samples.py").read_text().splitlines()) < 120
    print(f"AST / <300 lines / vision layering / no training: PASS ({len(files)} Python files)", flush=True)
    sys.path.insert(0, str(BACKEND))
    import app.config as config
    import pytest

    with tempfile.TemporaryDirectory(prefix="wp1-tests-") as temp:
        # Override before importing app modules: neither Settings nor its post-init reads .env.
        config.ENV_FILE = Path(temp) / "absent-dotenv"
        config._read_dotenv_map = lambda: {}
        config.get_settings.cache_clear()
        config.get_settings = lambda: config.Settings(_env_file=None, log_dir=temp)
        os.chdir(BACKEND.parent)
        return pytest.main([
            "--noconftest", "-q", "backend/tests/test_stage2_unit.py",
            "backend/tests/test_stage3_vision.py", "backend/tests/test_wp1_unit.py",
            "-k", "not real_tless and not service_inspection_db_roundtrip",
        ])


if __name__ == "__main__":
    raise SystemExit(main())
