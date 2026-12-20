"""Acceptance contracts for the standalone Go release."""
import re
from pathlib import Path


def test_source_is_go_and_not_python_runtime():
    root = Path(__file__).resolve().parents[1]
    assert (root / 'main.go').is_file(), 'missing Go entry point'
    assert not (root / 'kino' / 'main.py').exists()


def test_go_launchers_and_tls_guide():
    root = Path(__file__).resolve().parents[1]
    for name in ('Dockerfile', 'start.command', 'deploy/app.yaml', 'deploy/Caddyfile'):
        text = (root / name).read_text().lower()
        assert 'python' not in text and 'uvicorn' not in text and 'fastapi' not in text
    assert 'go build' in (root / 'Dockerfile').read_text()
    guide = (root / 'docs/HTTPS.md').read_text()
    assert all(x in guide for x in ('./deploy.sh', 'AAAA', 'Caddy', 'caddy_data', 'openssl'))
    assert 'docs/HTTPS.md' in (root / 'README.md').read_text()


def test_embedded_frontend_security_and_ranges(api):
    first = api.get('/')
    assert first.status_code == 200 and 'Киновечер' in first.text
    nonce = re.search(r'nonce="([\w-]{24})"', first.text)[1]
    assert f"'nonce-{nonce}'" in first.headers['content-security-policy']
    assert 'unsafe-eval' not in first.headers['content-security-policy']
    assert first.headers['cache-control'] == 'no-store'
    assert nonce not in api.get('/').text
    assert '/* CLIENT */' not in first.text and '/* THEME */' not in first.text
    for path in ['/static/', '/.env.https', '/web/index.html', '/go.mod']:
        assert api.get(path).status_code == 404
    media = api.get('/static/sintel.mp4', headers={'Range': 'bytes=4-7'})
    assert media.status_code == 206 and media.content == b'ftyp'
    assert 'javascript' in api.get('/static/vendor/hls-1.7.5.min.mjs').headers['content-type']
    assert api.get('/healthz').status_code == 200
