"""Deployment checks with isolated configuration and no live services."""
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

import src.config as config_module
from src.config import DEFAULT_PORT, local_port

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
def test_local_port_prefers_env_over_config(monkeypatch):
    monkeypatch.setenv("JOBTRACK_PORT", "18081")
    assert local_port() == 18081


@pytest.mark.offline
def test_local_port_uses_default_when_env_and_config_missing(monkeypatch):
    monkeypatch.delenv("JOBTRACK_PORT", raising=False)
    monkeypatch.setattr(config_module, "get", lambda *args, **kwargs: kwargs.get("default"))
    assert DEFAULT_PORT == 18728
    assert local_port() == 18728


@pytest.mark.offline
def test_local_port_reads_config_app_port(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("app:\n  port: 19123\n", encoding="utf-8")
    monkeypatch.delenv("JOBTRACK_PORT", raising=False)
    monkeypatch.setenv("JOBTRACK_CONFIG", str(cfg))
    config_module.load_config.cache_clear()
    try:
        assert local_port() == 19123
    finally:
        config_module.load_config.cache_clear()


@pytest.mark.offline
def test_local_port_rejects_invalid_values(monkeypatch):
    monkeypatch.setenv("JOBTRACK_PORT", "70000")
    with pytest.raises(ValueError):
        local_port()
    monkeypatch.setenv("JOBTRACK_PORT", "abc")
    with pytest.raises(ValueError):
        local_port()


@pytest.mark.offline
def test_example_config_port_matches_default():
    data = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    assert data["app"]["port"] == config_module.DEFAULT_PORT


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
