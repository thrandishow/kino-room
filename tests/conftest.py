"""Run the actual Go executable on its own ephemeral loopback port."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import subprocess

import httpx
import pytest
from websockets.sync.client import connect


@pytest.fixture(scope="session")
def base_url(tmp_path_factory):
    root = Path(__file__).resolve().parents[1]
    if os.environ.get("KINO_TEST_BINARY"):
        binary = Path(os.environ["KINO_TEST_BINARY"]).resolve(strict=True)
    else:
        binary = tmp_path_factory.mktemp("bin") / "kino-room"
        subprocess.run(["go", "build", "-o", binary, "."], cwd=root, check=True)
    where = tmp_path_factory.mktemp("server")
    env = {**os.environ, "TMPDIR": str(where), "FORWARDED_ALLOW_IPS": ""}
    server = subprocess.Popen([binary, "-listen", "127.0.0.1:0"], cwd=where, env=env,
                              stdout=subprocess.PIPE, text=True)
    assert server.stdout is not None
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(server.stdout, selectors.EVENT_READ)
            assert selector.select(10), 'server did not start'
        url = server.stdout.readline().strip()
        assert url.startswith("http://127.0.0.1:") and url.split(":")[-1].isdigit(), url
        yield url
    finally:
        server.terminate()
        try:
            assert server.wait(timeout=12) == 0
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
            raise
        finally:
            server.stdout.close()
        assert not list(where.glob("kinoroom-*"))


@pytest.fixture
def api(base_url):
    with httpx.Client(base_url=base_url, trust_env=False, headers={"Origin": base_url}) as client:
        yield client


def send(ws, **data):
    ws.send(json.dumps(data))


def read(ws, kind):
    data = json.loads(ws.recv(timeout=2))
    assert data['type'] == kind, data
    return data


@contextmanager
def viewer(api, room, name='Оля'):
    origin = api.headers['Origin']
    with connect(origin.replace('http:', 'ws:') + '/live', origin=origin, proxy=None) as ws:
        send(ws, type='join', room=room, name=name, icon=0)
        yield ws, read(ws, 'welcome')