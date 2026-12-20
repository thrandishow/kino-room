"""One event loop owns all room mutations; only socket writers await I/O."""
import asyncio
import re
import secrets
import time
from urllib.parse import unquote, urlsplit
from collections import deque
from dataclasses import dataclass, field

from fastapi import WebSocket

CAPACITY = 8
TRAILER = {"kind": "trailer", "id": "preview", "title": "Синтел · Трейлер", "src": "/static/trailer.mp4"}
DEMO = {"kind": "demo", "id": "sintel", "title": "Синтел", "src": "/static/sintel.mp4"}


def clean(value, size):
    if not isinstance(value, str):
        return ""
    return " ".join(value.encode("utf8", "replace").decode().split())[:size]


DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.ASCII)


def linked_movie(url):
    """Validate syntax locally. No server-side fetch, proxy or DNS resolution."""
    if not isinstance(url, str) or not 1 <= len(url) <= 3000:
        return None
    if not url.isprintable() or any(ch in url for ch in (' ', '#', '\\')):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ''
        if (parts.scheme != 'https' or parts.username is not None or not host.isascii()
                or parts.port not in (443, None) or parts.netloc.endswith(':')
                or len(host) > 253 or not DOMAIN.fullmatch(host)
                or host.split('.')[-1] in ('localhost', 'localdomain', 'local', 'lan', 'internal', 'home', 'arpa')):
            return None
    except ValueError:
        return None
    name = unquote(parts.path.rsplit('/', 1)[-1])
    stem = re.sub(r'\.(?:mp4|webm|m4v|m3u8)$', '', name, flags=re.IGNORECASE)
    title = clean(stem, 100) or 'Видео по ссылке'
    return {'id': secrets.token_urlsafe(18), 'kind': 'link', 'src': url, 'title': title,
            'format': 'hls' if name.lower().endswith('.m3u8') else 'video'}


@dataclass
class Member:
    id: int
    name: str
    icon: int
    mic: bool = False
    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=64))
    reserved: int = 0
    next_progress: float = 0.0
    upload_reader: asyncio.Task | None = None

    def public(self):
        return {"id": self.id, "name": self.name, "icon": self.icon, "mic": self.mic}

    def push(self, msg):
        # Shed late audio and progress to leave room for playback controls.
        if self.queue.qsize() >= 12 and (isinstance(msg, bytes) or msg.get("type") == "progress"):
            return
        if not self.queue.full():
            self.queue.put_nowait(msg)

    async def writer(self, ws: WebSocket):
        while True:
            msg = await self.queue.get()
            send = ws.send_bytes if isinstance(msg, bytes) else ws.send_json
            await asyncio.wait_for(send(msg), timeout=5)


class Room:
    def __init__(self):
        self.members: dict[int, Member] = {}
        self.empty_since = time.monotonic()
        self.title = "Домашний зал"
        self.history = deque(maxlen=80)
        self.source = DEMO
        self.file = None
        self.playing = False
        self.position = 0.0
        self.anchor = time.monotonic()
        self.revision = 0

    @property
    def host(self):
        return next(iter(self.members), None)

    @property
    def reserved(self):
        # A departing host's request may finish after a new upload has started.
        owner = self.members.get(self.host)
        return owner.reserved if owner else 0

    def roster(self):
        return {"title": self.title, "host": self.host, "members": [m.public() for m in self.members.values()]}

    def state(self):
        elapsed = (time.monotonic() - self.anchor) if self.playing else 0
        return {"source": self.source, "playing": self.playing,
                "position": self.position + elapsed, "revision": self.revision}

    def set_clock(self, position, playing):
        self.position, self.playing = position, playing
        self.anchor = time.monotonic()
        self.revision += 1
        self.broadcast({"type": "state", **self.state()})

    def select(self, source, file=None, *, playing=False):
        self.source, self.file = source, file
        self.set_clock(0.0, playing)

    def audio(self, member, frame):
        # 20 ms of signed little-endian 16 kHz mono PCM. Never trust a client-supplied ID.
        if member.mic and len(frame) == 640:
            self.broadcast(bytes([member.id]) + frame, exclude=member)

    def handle(self, member, event):
        kind = event.get("type")
        if kind == "control" and event.get("source") == self.source["id"]:
            pos, playing = event.get("position"), event.get("playing")
            if type(pos) in (float, int) and 0 <= pos <= 604800 and type(playing) is bool:
                self.set_clock(pos, playing)
        elif kind == "progress":
            # A local observation is not a seek. Reject old samples even when
            # a built-in movie has been selected again under the same ID.
            revision, mode, pos = event.get("revision"), event.get("mode"), event.get("position")
            if (event.get("source") != self.source["id"] or type(revision) is not int
                    or revision != self.revision):
                return
            if mode == "pending":
                if pos is not None:
                    return
            elif mode not in ("playing", "paused", "buffering") or type(pos) is not int or not 0 <= pos <= 604800:
                return
            now = time.monotonic()
            if now < member.next_progress:
                return
            member.next_progress = now + .15
            self.broadcast({"type": "progress", "id": member.id, "source": self.source["id"],
                            "revision": revision, "position": pos, "mode": mode}, exclude=member)
        elif kind == "mic" and type(event.get("on")) is bool:
            member.mic = event["on"]
            self.broadcast({"type": "members", **self.roster()})
        elif kind in ("demo", "trailer") and self.host == member.id and not self.reserved:
            self.select(DEMO if kind == "demo" else TRAILER)
        elif kind in ("link", "link_check"):
            if self.host != member.id or self.reserved:
                member.push({"type": "link_error", "reason": "host" if self.host != member.id else "busy"})
                return
            source = linked_movie(event.get("url"))
            if not source:
                member.push({"type": "link_error", "reason": "url"})
                return
            if kind == "link_check":
                member.push({"type": "link_ready", "source": source})
            else:
                self.select(source, playing=True)
        elif kind == "rename" and self.host == member.id:
            self.title = clean(event.get("name"), 36) or self.title
            self.broadcast({"type": "members", **self.roster()})
        elif kind == "profile":
            member.name = clean(event.get("name"), 24) or member.name
            icon = event.get("icon")
            if type(icon) is int and 0 <= icon < 6:
                member.icon = icon
            self.broadcast({"type": "members", **self.roster()})
        elif kind == "chat":
            text = clean(event.get("text"), 500)
            if text:
                message = {"type": "chat", "name": member.name, "icon": member.icon,
                           "text": text, "time": int(time.time() * 1000)}
                self.history.append(message)
                self.broadcast(message)
        elif kind == "ping":
            echo = event.get("echo")
            if type(echo) in (float, int) and 0 <= echo < 1e15:
                member.push({"type": "state", **self.state(), "echo": echo})

    def broadcast(self, msg, exclude=None):
        for member in self.members.values():
            if member is not exclude:
                member.push(msg)

    def join(self, payload):
        slot = next(i for i in range(1, CAPACITY + 1) if i not in self.members)
        icon = payload.get("icon")
        member = Member(slot, clean(payload.get("name"), 24) or f"Гость {slot}",
                        icon if type(icon) is int and 0 <= icon < 6 else (slot-1)%6)
        self.members[slot] = member
        member.push({"type": "welcome", "id": slot, "token": member.token,
                     "state": self.state(), "history": list(self.history), **self.roster()})
        self.broadcast({"type": "members", **self.roster()}, exclude=member)
        return member

    def leave(self, member):
        self.members.pop(member.id)
        if member.upload_reader is not None:
            member.upload_reader.cancel()
        self.broadcast({"type": "members", **self.roster()})
        if not self.members:
            self.set_clock(self.state()["position"], False)
            self.empty_since = time.monotonic()
