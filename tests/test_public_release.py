"""Deployment checks with isolated configuration and no live services."""
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.offline
def test_clean_start_without_private_data(tmp_path):
    database = tmp_path / 'blank.db'
    env = {
        **os.environ,
        'JOBTRACK_CONFIG': str(ROOT / 'config.example.yaml'),
        'JOBTRACK_DB_URL': f'sqlite:///{database.as_posix()}',
        'JOBTRACK_SHARE': '0',
    }
    script = '''
from fastapi.testclient import TestClient
from app import app
with TestClient(app, client=("127.0.0.1", 1234)) as client:
    assert client.get("/workspace").status_code == 200
    result = client.get("/api/workspace/data")
    assert result.status_code == 200
    assert all(result.json()[key] == [] for key in ("jobs", "companies", "sources", "rounds"))
    assert "手动同步飞书" not in client.get("/aggregate").text
'''
    subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=env, check=True, timeout=30)
    assert database.is_file()


@pytest.mark.offline
def test_example_has_no_personal_targets_or_enabled_integrations():
    data = yaml.safe_load((ROOT / 'config.example.yaml').read_text(encoding='utf-8'))
    assert not data['preferences']['target_cities']
    assert not data['preferences']['preferred_keywords']
    assert not data['share']['enabled']
    assert not data['ai']['auto_enrich']
    sources = data['sources']['aggregators']
    assert all(not sources[k]['enabled'] for k in ('feishu', 'nowcoder', 'guopin'))
    assert all(not sources['feishu'][k] for k in ('host', 'base_token', 'table_id', 'view_id'))
