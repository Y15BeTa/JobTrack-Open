"""Conservative tripwire for staged files and CI checkouts, not a privacy guarantee."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import PurePosixPath

ALLOWED_ROOT = {'.gitignore', 'README.md', 'CONTRIBUTING.md', 'LICENSE', 'CHANGELOG.md',
                'app.py', 'requirements.txt', 'pytest.ini', 'config.example.yaml', '启动.command'}
ALLOWED_DIR = {'src', 'static', 'templates', 'extension', 'tests', 'requirements', 'tools', 'docs', 'skills', 'examples'}
GITHUB_TEMPLATES = {'.github/pull_request_template.md'}
ALLOWED_TEXT = {'.css', '.html', '.js', '.json', '.md', '.py', '.svg', '.txt', '.yaml', '.yml'}
PUBLIC_ICONS = {'static/apple-touch-icon.png', 'static/favicon.ico'}
PUBLIC_IMAGE_DIR = ('docs', 'images')
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
BLOCK_PARTS = {'data', 'private', 'backups', 'exports', '.venv', '__pycache__', 'attachments'}
PRIVATE_MARKERS = {
    'local path': rb'(?:/(?:Users|home)/[A-Za-z0-9_.-]+/|[A-Za-z]:[\\/]+Users[\\/]+[A-Za-z0-9_.-]+)',
    'common credential formats': rb'(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-(?:proj-)?[A-Za-z0-9_-]{24,}|-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----)',
}


def is_public_image(name: str) -> bool:
    """Reviewed README screenshots live only in docs/images/*.png."""
    p = PurePosixPath(name)
    return (len(p.parts) == 3 and p.parts[:2] == PUBLIC_IMAGE_DIR
            and p.suffix.lower() == '.png' and '..' not in p.parts
            and not any(part.startswith('.') for part in p.parts))


def allowed(name: str) -> bool:
    p = PurePosixPath(name)
    if name in ALLOWED_ROOT or name in PUBLIC_ICONS or name in GITHUB_TEMPLATES:
        return True
    if is_public_image(name):
        return True
    if p.parts[:2] == ('.github', 'workflows'):
        return len(p.parts) == 3 and p.suffix in {'.yml', '.yaml'}
    if not p.parts or p.parts[0] not in ALLOWED_DIR or p.suffix not in ALLOWED_TEXT:
        return False
    if p.parts[0] == 'skills' and (len(p.parts) < 3 or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', p.parts[1])):
        return False
    if p.parts[0] == 'examples' and p.parts[:2] != ('examples', 'workspace'):
        return False
    lowered = tuple(part.lower() for part in p.parts)
    return not BLOCK_PARTS.intersection(lowered) and not (
        any(part.startswith('.') for part in lowered)
        or lowered[-1].startswith('config.local.')
        or lowered[-1] in {'agents.md', 'agent-exercise.md'}
    )


def main() -> int:
    indexed = subprocess.check_output(['git', 'ls-files', '--stage', '-z'])
    entries = [item.split(b'\t', 1) for item in indexed.split(b'\0') if item]
    if not entries:
        print('No staged files; stage the reviewed files first.', file=sys.stderr)
        return 1
    findings = []
    for metadata, raw in entries:
        mode, blob, stage = metadata.split()
        name = raw.decode('utf-8')
        if mode not in (b'100644', b'100755') or stage != b'0' or not allowed(name):
            findings.append((name, 'unexpected path or file type'))
            continue
        data = subprocess.check_output(['git', 'cat-file', 'blob', blob.decode()])
        image = is_public_image(name)
        if len(data) > 1_000_000 or (b'\0' in data and name not in PUBLIC_ICONS and not image):
            findings.append((name, 'oversized or binary file'))
        if image and not data.startswith(PNG_SIGNATURE):
            findings.append((name, 'invalid PNG image'))
        for label, pattern in PRIVATE_MARKERS.items():
            if re.search(pattern, data, re.IGNORECASE):
                findings.append((name, label))
    if findings:
        for name, reason in findings:
            print(f'{name}: {reason}', file=sys.stderr)
        return 1
    print(f'Public-tree checks passed for {len(entries)} indexed files.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
