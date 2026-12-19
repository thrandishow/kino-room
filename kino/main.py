import asyncio
import json
import secrets
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect

from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.concurrency import run_in_threadpool

from .room import CAPACITY, Room, clean

rooms: dict[str, Room] = {}


def expire_idle(now):
    for key, room in list(rooms.items()):
        if not room.members and not room.reserved and now - room.empty_since >= 7200:
            rooms.pop(key)


async def sweep():
    while True:
        await asyncio.sleep(60)
        expire_idle(time.monotonic())


@asynccontextmanager
async def lifespan(app):
    worker = asyncio.create_task(sweep())
    try:
        yield
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
        rooms.clear()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


ROOT = Path(__file__).resolve().parents[1]
app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')


def check_origin(conn):
    origin = conn.headers.get("origin")
    scheme = "https" if conn.url.scheme in ("https", "wss") else "http"
    return origin == f"{scheme}://{conn.headers.get('host')}"


@app.post("/api/rooms", status_code=201)
async def create_room(request: Request):
    if not check_origin(request):
        raise HTTPException(403)
    if len(rooms) >= 128:
        raise HTTPException(503, "Попробуйте позже")
    key = secrets.token_urlsafe(18)
    rooms[key] = Room()
    return {"id": key}


@app.websocket("/live")
async def live(ws: WebSocket):
    if not check_origin(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive_text(), 8)
        data = json.loads(first) if len(first) <= 1024 else None
        if not isinstance(data, dict) or data.get("type") != "join":
            raise ValueError
    except (ValueError, KeyError, TimeoutError, RecursionError):
        await ws.close(code=4400)
        return
    except WebSocketDisconnect:
        return
    room = rooms.get(str(data.get("room")))
    if room is None or len(room.members) >= CAPACITY:
        await ws.close(code=4404 if room is None else 4409)
        return
    member = room.join(data)

    async def read_messages():
        while True:
            event = await ws.receive()
            if event["type"] == "websocket.disconnect":
                break
            if event.get("bytes"):
                room.audio(member, event["bytes"])
                continue
            text = event.get("text")
            if text and len(text) <= 4096:
                with suppress(ValueError, RecursionError):
                    body = json.loads(text)
                    if isinstance(body, dict):
                        room.handle(member, body)

    reader = asyncio.create_task(read_messages())
    writer = asyncio.create_task(member.writer(ws))
    try:
        done, _ = await asyncio.wait((reader, writer), return_when=asyncio.FIRST_COMPLETED)
    finally:
        # Release the slot before waiting for a stalled connection to close.
        room.leave(member)
        reader.cancel()
        writer.cancel()
        await asyncio.gather(reader, writer, return_exceptions=True)
    if reader not in done:
        with suppress(WebSocketDisconnect, OSError, RuntimeError):
            await asyncio.wait_for(ws.close(code=1011), 1)
    for task in done:
        with suppress(WebSocketDisconnect, OSError):
            task.result()

GIB = 1024 ** 3
MAX_MOVIE, TOTAL_BUDGET = 8 * GIB, 24 * GIB
UPLOAD_IDLE_TIMEOUT = 30


def current_host(room, key):
    owner = room.members.get(room.host)
    return owner is not None and secrets.compare_digest(key, 'Bearer ' + owner.token)


@app.put('/api/film', status_code=201)
async def upload(request: Request):
    key = request.headers.get('authorization', '')
    if not check_origin(request) or not key.isascii():
        raise HTTPException(403)
    room = next((r for r in rooms.values() if current_host(r, key)), None)
    if room is None:
        raise HTTPException(403)
    if room.reserved:
        raise HTTPException(409, 'Дождитесь окончания загрузки')
    length = request.headers.get('content-length', '')
    if not length.isascii() or not length.isdigit() or len(length) > 12:
        raise HTTPException(411, 'Неизвестен размер файла')
    size = int(length)
    if size < 12 or size > MAX_MOVIE:
        raise HTTPException(413, 'Поддерживаются фильмы до 8 ГиБ')
    if sum(r.reserved + r.source.get('size', 0) for r in rooms.values()) + size > TOTAL_BUDGET:
        raise HTTPException(507, 'На сервере недостаточно места')
    mime = request.headers.get('content-type')
    if mime not in ('video/mp4', 'video/webm'):
        raise HTTPException(415, 'Выберите видео MP4 или WebM')
    title = clean(unquote(request.headers.get('x-title', '')), 100) or 'Мой фильм'
    owner = room.members[room.host]
    owner.reserved = size
    file = None
    try:
        # Only server-generated names, never the path or file name from the browser.
        file = tempfile.NamedTemporaryFile(prefix='kinoroom-')
        head = b''
        total = 0
        stream = request.stream()
        while True:
            if not current_host(room, key):
                raise HTTPException(403)
            # Interrupt only the network read, never a worker writing the file.
            owner.upload_reader = asyncio.create_task(anext(stream, None))
            try:
                part = await asyncio.wait_for(owner.upload_reader, UPLOAD_IDLE_TIMEOUT)
            except TimeoutError as err:
                raise HTTPException(408, 'Истекло время ожидания данных фильма') from err
            except asyncio.CancelledError:
                if not current_host(room, key):
                    raise HTTPException(403) from None
                raise
            finally:
                owner.upload_reader = None
            if part is None:
                break
            if not part:
                continue
            total += len(part)
            if total > size:
                raise HTTPException(413)
            if len(head) < 12:
                head += part[:12-len(head)]
                if len(head) == 12:
                    match = head[4:8] == b'ftyp' if mime == 'video/mp4' else head[:4] == b'\x1aE\xdf\xa3'
                    if not match:
                        raise HTTPException(415, 'Контейнер не совпадает с форматом файла')
            await run_in_threadpool(file.write, part)
        if total != size:
            raise HTTPException(400, 'Файл загружен не полностью')
        await run_in_threadpool(file.flush)
        if not current_host(room, key):
            raise HTTPException(403)
        fid = secrets.token_urlsafe(24)
        room.select({'kind': 'file', 'title': title, 'src': f'/media/{fid}',
                     'id': fid, 'mime': mime, 'size': size}, file)
        return {'id': fid}
    except OSError as err:
        raise HTTPException(507, 'Не удалось сохранить фильм') from err
    finally:
        owner.reserved = 0
        if file and file is not room.file:
            file.close()


class MovieResponse(FileResponse):
    def __init__(self, room):
        # Retain this particular temp file until the last in-flight range is served.
        self.movie = room.file
        super().__init__(self.movie.name, media_type=room.source['mime'], headers={
            'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
            'Content-Security-Policy': "default-src 'none'; sandbox",
            'Cross-Origin-Resource-Policy': 'same-origin'})


@app.api_route('/media/{fid}', methods=['GET', 'HEAD'])
async def media(fid: str):
    for room in rooms.values():
        if room.file and room.source['id'] == fid:
            return MovieResponse(room)
    raise HTTPException(404)

@app.get('/', response_class=HTMLResponse)
def index():
    # Assemble the local frontend in one response; no JS runtime or CDN required.
    frontend = ROOT / 'web'
    template = (frontend / 'index.html').read_text(encoding='utf-8')
    styles = (frontend / 'style.css').read_text(encoding='utf-8')
    js = '\n'.join((frontend / name).read_text(encoding='utf-8')
                   for name in ('icons.js', 'player.js', 'voice.js', 'app.js', 'social.js', 'source.js', 'links.js'))
    nonce = secrets.token_urlsafe(18)
    html = template.replace('/* THEME */', styles).replace('/* CLIENT */', js).replace('__NONCE__', nonce)
    return HTMLResponse(html, headers={
        'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
        'Permissions-Policy': 'camera=(), microphone=(self), geolocation=()',
        'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': (f"default-src 'self'; script-src 'self' 'nonce-{nonce}'; "
                                    "style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss: https:; "
                                    "media-src 'self' blob: https:; frame-ancestors 'none'; "
                                    "object-src 'none'; base-uri 'none'; form-action 'self'")
    })
