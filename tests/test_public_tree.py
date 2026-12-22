"""Publishing-route regression tests; never use real private files as fixtures."""
import subprocess
import sys
from pathlib import Path

import pytest

from tools.check_public_tree import allowed

CHECKER = Path(__file__).resolve().parents[1] / 'tools' / 'check_public_tree.py'


@pytest.mark.offline
@pytest.mark.parametrize('name', [
    '.github/pull_request_template.md',
    'skills/prepare-application/SKILL.md',
    'skills/prepare-application/references/checklist.md',
    'examples/workspace/company/example/README.md',
    'docs/images/workspace-dashboard.png',
    'docs/images/discovery.png',
])
def test_public_workflow_routes_allowed(name):
    assert allowed(name)


@pytest.mark.offline
@pytest.mark.parametrize('name', [
    'data/jobtrack.db',
    'skills/prepare-application/private/notes.md',
    'examples/workspace/.env',
    'examples/workspace/archive/resume.pdf',
    'examples/workspace/CONFIG.LOCAL.YAML',
    'examples/workspace/nested/.private/notes.md',
    'examples/other/README.md',
    'skills/prepare-application/AGENTS.md',
    'docs/agent-exercise.md',
    '.github/extra.json',
    'docs/dashboard.png',
    'docs/images/nested/dashboard.png',
    'docs/images/dashboard.jpg',
    'docs/images/.hidden.png',
    'static/dashboard.png',
])
def test_private_or_unreviewed_routes_blocked(name):
    assert not allowed(name)


@pytest.mark.offline
def test_checker_scans_index_even_after_worktree_is_cleaned(tmp_path):
    def git(*args):
        return subprocess.run(['git', *args], cwd=tmp_path, check=True, capture_output=True)

    git('init', '-q')
    relative = 'skills/prepare-application/SKILL.md'
    target = tmp_path / relative
    target.parent.mkdir(parents=True)
    target.write_text('# Synthetic example\n', encoding='utf-8')
    git('add', '--', relative)
    command = [sys.executable, str(CHECKER)]
    assert subprocess.run(command, cwd=tmp_path, capture_output=True).returncode == 0

    # Use a fake machine path, not a real name, token, or directory.
    target.write_text('Example location: ' + '/Users' + '/mockuser/mockdir\n', encoding='utf-8')
    git('add', '--', relative)
    target.write_text('# Edited after staging\n', encoding='utf-8')
    reject = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert reject.returncode == 1
    assert 'local path' in reject.stderr


@pytest.mark.offline
def test_checker_allows_reviewed_doc_png_and_checks_signature(tmp_path):
    def git(*args):
        return subprocess.run(['git', *args], cwd=tmp_path, check=True, capture_output=True)

    git('init', '-q')
    relative = 'docs/images/workspace-dashboard.png'
    target = tmp_path / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(b'\x89PNG\r\n\x1a\n' + b'\0' * 64)
    git('add', '--', relative)
    command = [sys.executable, str(CHECKER)]
    assert subprocess.run(command, cwd=tmp_path, capture_output=True).returncode == 0

    target.write_bytes(b'not a png')
    git('add', '--', relative)
    reject = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert reject.returncode == 1
    assert 'PNG' in reject.stderr
