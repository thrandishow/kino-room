"""Run the actual ASGI stack on an ephemeral loopback socket."""
import json
import socket
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
import uvicorn
from websockets.sync.client import connect


@pytest.fixture(scope="session")
def base_url():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        config = uvicorn.Config("kino.main:app", ws="websockets-sansio", log_level="warning")
        config.load()
        server = uvicorn.Server(config)
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 8
            while not server.started:
                assert worker.is_alive() and time.monotonic() < deadline, 'server did not start'
                time.sleep(.01)
            yield url
        finally:
            server.should_exit = True
            worker.join(timeout=8)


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
