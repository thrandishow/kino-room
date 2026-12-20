"""Validate the Compose model offline; these tests never start a container."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def compose(secure=False, configured=True):
    if not shutil.which('docker') or subprocess.run(
        ['docker', 'compose', 'version'], capture_output=True, timeout=15
    ).returncode:
        pytest.skip('Docker Compose not installed')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KINO_', 'COMPOSE_'))}
    args = ['docker', 'compose', '--env-file', os.devnull, '-f', 'compose.yaml']
    if secure:
        args[-1] = 'compose.https.yaml'
        if configured:
            env.update(KINO_DOMAIN='cinema.example.org', KINO_PASSWORD_HASH='test-only-placeholder')
    proc = subprocess.run(args + ['config', '--format', 'json'], env=env, cwd=ROOT,
                          capture_output=True, text=True, timeout=15)
    if configured:
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)
    return proc


def test_local_only_by_default():
    services = compose()['services']
    assert list(services) == ['app']
    app = services['app']
    assert len(app['ports']) == 1 and app['ports'][0]['host_ip'] == '127.0.0.1'
    assert app['ports'][0]['target'] == 8765 and 'ALL' in app['cap_drop']
    assert app['restart'] == 'unless-stopped' and app['healthcheck']['test']
    assert '/healthz' in ' '.join(app['healthcheck']['test'])
    assert 'python' not in ' '.join(app['healthcheck']['test'])


def test_https_routes_only_via_proxy():
    model = compose(secure=True)
    app, proxy = model['services']['app'], model['services']['caddy']
    assert not app.get('ports') and set(app['networks']) == {'backend'}
    assert model['networks']['backend']['internal']
    # Pin both: app boots first, so an automatic lease can take Caddy's IP.
    app_ip = (app['networks']['backend'] or {}).get('ipv4_address')
    assert app_ip and app_ip != proxy['networks']['backend']['ipv4_address']
    assert app['environment']['FORWARDED_ALLOW_IPS'] == proxy['networks']['backend']['ipv4_address']
    assert 'KINO_PASSWORD_HASH' not in app['environment']
    assert {p['target'] for p in proxy['ports']} == {80, 443}
    assert proxy['environment']['KINO_DOMAIN'] == 'cinema.example.org'
    assert proxy['depends_on']['app']['condition'] == 'service_healthy'
    assert any(v['target'] == '/data' and v['type'] == 'volume' for v in proxy['volumes'])


def test_no_public_mode_without_configuration():
    result = compose(secure=True, configured=False)
    assert result.returncode and ('KINO_DOMAIN' in result.stderr or 'KINO_PASSWORD_HASH' in result.stderr)


def test_setup_refuses_invalid_domain_before_writing():
    attempt = subprocess.run(['bash', 'deploy.sh', 'not-a-domain:99/secret'], cwd=ROOT,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    assert attempt.returncode and 'домен' in attempt.stderr.lower()
