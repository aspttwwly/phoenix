"""Read-only EX01 evidence export and preservation audit; never dispatch work."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from collaboration.ex01_registry import verify_original_source  # noqa: E402
from collaboration.workspace_factory import workspace_manager  # noqa: E402
from scripts.ex01_step import DATA, OwnerClient, atomic_json  # noqa: E402

PROOF = ROOT / '.model_committee_backups/ex01_verification'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprint(database):
    connection = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)
    try:
        connection.execute('BEGIN')
        result = {}
        for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            rows = connection.execute('SELECT * FROM "' + name.replace('"', '""') + '"').fetchall()
            encoded = json.dumps(sorted(rows, key=repr), ensure_ascii=True, sort_keys=True, default=str).encode()
            result[name] = {'rows': len(rows), 'sha256': hashlib.sha256(encoded).hexdigest()}
        return result
    finally:
        connection.close()


def main():
    receipt = json.loads((DATA / 'ex01-seed.json').read_text(encoding='utf-8'))
    client = OwnerClient(8784, DATA)
    handoff = client.request('/engineering/tasks/' + receipt['task_id'] + '/handoff')
    state = client.request('/engineering/tasks/' + receipt['task_id'])
    task = client.request('/tasks/' + receipt['task_id'])
    conversation = client.request('/conversations/tasks/' + receipt['task_id'])
    stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime('%Y%m%d_%H%M%S')
    destination = PROOF / ('export_' + stamp)
    destination.mkdir(parents=True, exist_ok=False)
    atomic_json(destination / 'handoff.json', handoff)
    (destination / 'handoff.md').write_text(handoff['markdown'], encoding='utf-8')
    atomic_json(destination / 'state.json', {'task': task, 'engineering': state, 'conversation': conversation})
    preserved = json.loads((PROOF / 'preservation.json').read_text(encoding='utf-8'))
    original = Path(preserved['original_root'])
    changed = [name for name, value in preserved['original_files'].items() if sha(original / name) != value['sha256']]
    roots = {'daily': ROOT, 'p3': ROOT / '.model_committee_backups/p3_preview',
             'p4': ROOT / '.model_committee_backups/p4_project_adapter_proof', 'p5': ROOT / '.model_committee_backups/p5_preview'}
    unchanged = {label: fingerprint(root / 'collaboration_data/phoenix.sqlite3') == preserved['databases'][label]
                 for label, root in roots.items()}
    def git(*arguments):
        return subprocess.run(['git', '--no-optional-locks', *arguments], cwd=ROOT,
                              capture_output=True, check=True).stdout
    snapshot = ROOT / '.model_committee_backups/p0_20261028_071721_49b57ce9/manifest.json'
    before = json.loads(snapshot.read_text(encoding='utf-8'))
    recreated = [item['path'] for item in before['records'] if item.get('absent') and (ROOT / item['path']).exists()]
    current = next(item for item in state['deliveries'] if item['delivery_id'] == state['current_delivery_id'])
    manager = workspace_manager(DATA, ROOT, state['workspace'])
    manager.verify_delivery(state['workspace'], current)
    for item in state['validations'] + state['reviews'] + state['acceptances']:
        manager.verify_artifacts(item.get('artifacts', []))
    model = json.loads((PROOF / 'model-source-reserialization.json').read_text(encoding='utf-8'))
    active_engineering = [item['job_id'] for item in state['jobs'] if item['status'] in {'queued', 'running'}
                          or item['status'] == 'state_unknown' and not item.get('resolved_at')]
    active_discussion = [item['job_id'] for item in conversation['jobs'] if item.get('active') or item['status'] == 'queued']
    acceptance = next((item for item in reversed(state['acceptances']) if item['delivery_id'] == current['delivery_id']
                       and not item.get('stale') and item['verdict'] == 'pass'), None)
    explicit_jobs = set()
    for path in (DATA / 'manual_steps').glob('*.json'):
        step = json.loads(path.read_text(encoding='utf-8'))
        job = step.get('result', {}).get('data', {}).get('job', {})
        if job.get('job_id') and step.get('step') == job.get('action'):
            explicit_jobs.add(job['job_id'])
    manually_triggered = all(item.get('created_by') == 'local_owner' and item['job_id'] in explicit_jobs
                             for item in state['jobs'])
    run_info = []
    for job in conversation['jobs']:
        detail = client.request('/conversations/jobs/' + job['job_id'])
        run = detail.get('run') or {}
        run_info.append({'job_id': job['job_id'], 'session_id': job['session_id'], 'status': job['status'],
                         'resolved_at': job.get('resolved_at'), 'configured_model': detail['session']['profile_snapshot']['model'],
                         'role': detail['session']['role'], 'native_session_id': run.get('native_session_id'),
                         'actual_model': run.get('actual_model'), 'usage': run.get('usage'),
                         'elapsed_seconds': run.get('elapsed_seconds')})
    report = {'schema': 'phoenix_ex01_final_audit_v1', 'at': dt.datetime.now(dt.timezone.utc).isoformat(),
              'task_id': task['task_id'], 'deeplink': receipt['deeplink'],
              'engineering_result': state['engineering_result'], 'research_result': state['research_result'],
              'task_status': task['status'], 'completion_kind': task.get('completion_kind'),
              'release_authorized': task.get('release_authorized'), 'acceptance_id': acceptance and acceptance['acceptance_id'],
              'current_delivery_id': current['delivery_id'], 'current_code_hash': current['code_hash'],
              'applied_source_matches_deepseek_response': current['code_hash'] == model['replacement_code_sha256'],
              'original_files_checked': len(preserved['original_files']), 'original_changed_files': changed,
              'registered_original_source': verify_original_source(), 'old_datasets_unchanged': unchanged,
              'head_unchanged': git('rev-parse', 'HEAD').decode().strip() == preserved['phoenix_head'],
              'index_unchanged': hashlib.sha256(git('ls-files', '--stage', '-z')).hexdigest() == preserved['phoenix_index_sha256'],
              'recreated_deleted_paths': recreated, 'active_engineering_jobs': active_engineering,
              'active_discussion_jobs': active_discussion, 'model_runs': run_info, 'discussion_budget': conversation['budget'],
              'engineering_budget': state.get('budget'), 'all_stages_explicit_owner_commands': manually_triggered,
              'user_personally_clicked_each_stage': False, 'operator_note': receipt['operator_note'],
              'export': str(destination), 'artifacts_verified': True,
              'validations': [{'id': item['validation_id'], 'delivery_id': item['delivery_id'], 'status': item['status'],
                               'stale': item.get('stale'), 'checks': item.get('summary', {}).get('checks'),
                               'failed': item.get('summary', {}).get('failed')} for item in state['validations']]}
    report['complete'] = bool(acceptance and state['engineering_result'] == 'passed' and not changed
                              and all(unchanged.values()) and report['head_unchanged'] and report['index_unchanged']
                              and not recreated and not active_engineering and not active_discussion
                              and report['applied_source_matches_deepseek_response'] and not report['release_authorized']
                              and manually_triggered)
    atomic_json(PROOF / ('audit_' + stamp + '.json'), report)
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
