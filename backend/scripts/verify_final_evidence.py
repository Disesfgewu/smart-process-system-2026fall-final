"""Read-only final evidence audit; never loads settings or opens dotenv files."""
from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / 'docs' / name for name in (
    'test-report.md', 'record.md', 'summary.md', 'progress.md', 'open-questions.md')]
EVIDENCE = ROOT / 'docs/evidence'
FILES = [EVIDENCE / name for name in (
    'stage-10-r4-app.log', 'stage-10-r4-pytest.txt', 'eval-40tasks-app.log',
    'eval-40tasks-5models.json', 'eval-40tasks-summary.json')]
FILES.append(ROOT / 'data/tless/eval_results.json')
FILES.append(EVIDENCE / 'stage-final-pytest.txt')
FINAL_SNAPSHOTS = [Path('/tmp') / f'final_pytest_snap_{suffix}.txt'
                   for suffix in ('before', 'after')]
HEX = re.compile(r'(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def review_snapshot():
    return {str(p.relative_to(ROOT)): sha(p)
            for p in (ROOT / 'docs/reviews').rglob('*') if p.is_file()}


def verify_r4():
    original = FILES[0].read_bytes().splitlines()
    assert len(original) == 2487
    report = DOCS[0].read_bytes()
    start = report.index('### r4 原字逐行檢核'.encode())
    end = report.index('### r4 快照來源補充'.encode(), start)
    section = report[start:end]
    block = section.split(b'```text\n', 1)[1].split(b'```', 1)[0]
    cursor, quoted = 0, 0
    for line in block.splitlines():
        omitted = re.fullmatch(r'\.\.\.（略去 (\d+) 行）\.\.\.'.encode(), line)
        if omitted:
            cursor += int(omitted[1])
        else:
            assert cursor < len(original) and original[cursor] == line, cursor + 1
            quoted += 1
            cursor += 1
    assert cursor == len(original)
    for marker in (b'[tool.call]', b'[db insert ', b'[db update ', b'[db delete ', b'| WARNING |'):
        assert marker in block, marker
    rows = re.findall(rb'^\| T(\d+) \|.*$', section, re.M)
    assert sorted(map(int, rows)) == list(range(1, 22))
    for row in section.splitlines():
        if not re.match(rb'^\| T\d+ \|', row):
            continue
        ids = re.findall(rb'`([0-9a-f]{8})`', row)
        assert ids
        for rid in ids:
            matches = [line for line in original if b' | ' + rid + b' | ' in line]
            assert matches and all(b'/api/health' not in line for line in matches)
            assert any(b'[API ' in line or b'[tool.call]' in line for line in matches)
    for task, rid in [('T2', 'dc01770e'), ('T7', 'df57aba9'), ('T16', '97c01d60')]:
        row = next(l for l in section.decode().splitlines() if l.startswith(f'| {task} |'))
        assert f'`{rid}`' in row
    return quoted


def verify_hashes():
    registry = {sha(p) for p in FILES}
    registry.update(sha(p) for p in FINAL_SNAPSHOTS)
    # Include historical references without opening environment or review files.
    for doc in DOCS:
        for value in re.findall(r'`([^`\n]+)`', doc.read_text()):
            if '.env' in value or 'reviews/' in value:
                continue
            candidates = [ROOT / value, EVIDENCE / value]
            if value in ['/tmp/pytest_snap_before.txt', '/tmp/pytest_snap_after.txt']:
                candidates.append(Path(value))
            for p in candidates:
                if p.is_file():
                    registry.add(sha(p))
    for name in ['pytest_snap_before.txt', 'pytest_snap_after.txt']:
        p = Path('/tmp') / name
        if p.is_file():
            registry.add(sha(p))
    count = 0
    for doc in DOCS:
        content = doc.read_text()
        for digest in HEX.findall(content):
            assert digest in registry, f'{doc.name}: unverified SHA-256 {digest}'
            count += 1
        for line in content.splitlines():
            digests = HEX.findall(line)
            if not digests:
                continue
            referenced = set()
            for value in re.findall(r'`([^`]+)`', line):
                if '.env' in value or 'reviews/' in value:
                    continue
                for p in [ROOT / value, EVIDENCE / value]:
                    if p.is_file():
                        referenced.add(sha(p))
            if referenced:
                assert set(digests) <= referenced, f'{doc.name}: hash/path mismatch'
        for p in FILES:
            row = f'| `{p.relative_to(ROOT)}` | `{sha(p)}` |'
            assert row in content, (doc.name, str(p))
    return count


def verify_final_pytest():
    assert sha(FILES[-1]) == 'ad51c87e00f7239bdb0e008d69346c556042f31d70e70694300de2b5985fae91'
    content = FILES[-1].read_text()
    assert '302 passed, 13 warnings in 104.92s' in content
    assert len(re.findall(r'^.* PASSED\s+\[\s*\d+%\]$', content, re.M)) == 302
    for reuse in ('True', 'False'):
        for mode in ('all', 'class', 'example'):
            assert f'test_locate_and_add_sample_share_tight_masked_crop[{reuse}-{mode}] PASSED' in content
    before, after = [p.read_bytes() for p in FINAL_SNAPSHOTS]
    assert before == after and len(before.splitlines()) == 26
    assert sha(FINAL_SNAPSHOTS[0]) == '10504cb4a5edff40db87be5a451ad761cf35e82e95bc0d3bcf6cb0a3ae2652e7'
    assert len({row.split(b'=')[0] for row in before.splitlines()}) == 26
    assert all(re.fullmatch(rb'[a-z0-9_]+=\d+', row) for row in before.splitlines())
    return 'FINAL_DB_SNAPSHOT_IDENTICAL'


def verify_model_results():
    models = json.loads(FILES[3].read_text())['models']
    log = FILES[2].read_text().splitlines()
    assert len(log) == 3003
    report = DOCS[0].read_text().split('### 零洩題 SPEC A01–A40', 1)[1]
    detail_rows = [line for line in report.splitlines() if re.match(r'^\| A\d{2} \|', line)]
    assert len(detail_rows) == 40
    for column, model in enumerate(models.values()):
        run = model['run_id']
        seconds = (Decimal(model['metrics']['avg_latency_ms']) / 1000).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP)
        for doc in [DOCS[0], DOCS[2]]:
            row = next(line for line in doc.read_text().splitlines()
                       if line.startswith(f"| {model['model_name']} | {run} |"))
            cells = [cell.strip() for cell in row.split('|')[1:-1]]
            assert cells[5] == str(seconds)
            for i, group in enumerate(model['by_task_type']):
                expected = '0/0' if run in [58, 59] else (
                    f"{group['tool_correct_count']}/{group['completed_count']}")
                assert cells[6+i] == expected
        progress = [line for line in log if '[eval.agent.progress]' in line
                    and f'run_id={run},' in line]
        assert len(progress) == 40
        observed = []
        llm_errors, rate_limited_tasks = 0, []
        previous = next(i for i, line in enumerate(log)
                        if '[eval.agent.start]' in line and f'run_id={run},' in line)
        for i, line in enumerate(progress, 1):
            assert f'task_index={i},' in line
            pair = re.search(r'tool_correct=(True|False), completed=(True|False)', line)
            observed.append(tuple(v == 'True' for v in pair.groups()))
            failure = next((f for f in model['failures'] if f['task_code'] == f'A{i:02d}'), None)
            expected = (failure['tool_correct'], failure['completed']) if failure else (True, True)
            assert observed[-1] == expected
            corrected = (False, False) if run in [58, 59] else expected
            cell = detail_rows[i-1].split('|')[column+2].strip()
            assert cell == '/'.join(str(int(x)) for x in corrected)
            current = log.index(line)
            exchanges = [entry for entry in log[previous:current] if '[llm.exchange]' in entry]
            llm_errors += sum("error='" in entry for entry in exchanges)
            if exchanges and 'HTTP 429:' in exchanges[-1]:
                rate_limited_tasks.append(i)
            if run in [58, 59]:
                assert exchanges and "error='" in exchanges[-1] and 'tool_calls=[]' in exchanges[-1]
                reasons = ('HTTP 503:', 'HTTP 429:') if run == 58 else ('All connection attempts failed',)
                assert any(reason in exchanges[-1] for reason in reasons)
            previous = current
        if run in [55, 56]:
            assert llm_errors == 0
        if run == 57:
            assert llm_errors == 18 and rate_limited_tasks == list(range(14, 22))
        assert sum(x[0] for x in observed) / 40 == model['metrics']['tool_accuracy']
        assert sum(x[1] for x in observed) / 40 == model['metrics']['completion_rate']
        for event in ['start', 'finish']:
            line = next(l for l in log if f'[eval.agent.{event}]' in l and f'run_id={run},' in l)
            assert line[11:23] in report
    assert json.loads(FILES[4].read_text()) == models['claude-haiku-5-5']
    return len(models) * 40


def verify_python():
    count = 0
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in {
            '.git', '.venv', 'venv', 'node_modules', '__pycache__', 'data', '.agents', '.codex', '.aws'}]
        for name in files:
            if name.endswith('.py'):
                p = Path(root) / name
                lines = len(p.read_bytes().splitlines())
                assert lines < 300, (str(p.relative_to(ROOT)), lines)
                count += 1
    return count


def verify_secrets():
    targets = DOCS + FILES + FINAL_SNAPSHOTS + [ROOT / p for p in (
        'backend/app/services/eval_checks.py', 'backend/tests/test_wp3_eval_unit.py',
        'backend/app/services/inspection.py', 'backend/tests/test_wp3_runtime_unit.py',
        'backend/scripts/verify_final_evidence.py')]
    patterns = [r'AIza[0-9A-Za-z_-]{35}', r'sk-ant-[0-9A-Za-z_-]{20,}',
                r'nvapi-[0-9A-Za-z_-]{20,}', r'sk-(?:proj-)?[0-9A-Za-z_-]{32,}',
                r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
                r'Bearer\s+[0-9A-Za-z_.-]{24,}']
    secrets = [v for k, v in os.environ.items() if len(v) >= 16
               and any(s in k.upper() for s in ('API_KEY', 'ENCRYPTION_KEY', 'ACCESS_TOKEN'))]
    for p in targets:
        content = p.read_text()
        assert not any(re.search(pattern, content) for pattern in patterns), f'secret pattern: {p.name}'
        assert not any(value in content for value in secrets), f'environment secret: {p.name}'
    return len(targets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review-baseline', type=Path, required=True,
                        help='JSON path-to-SHA snapshot captured before edits')
    args = parser.parse_args()
    os.chdir(ROOT)
    assert review_snapshot() == json.loads(args.review_baseline.read_text()), 'reviews changed'
    assert '287 passed, 13 warnings in 101.61s' in FILES[1].read_text()
    print(json.dumps(dict(
        final_pytest=verify_final_pytest(),
        r4_verbatim_lines=verify_r4(), sha256_references=verify_hashes(),
        model_task_results=verify_model_results(), python_files_under_300=verify_python(),
        secret_scan_files=verify_secrets(), reviews_unchanged=True,
        dotenv_opened=False), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
