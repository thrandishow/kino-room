from contextlib import contextmanager

from conftest import viewer, read, send


def test_invite_presence_and_host_transfer(api):
    first = api.post('/api/rooms')
    assert first.status_code == 201
    room = first.json()['id']
    assert len(room) >= 22 and api.post('/api/rooms').json()['id'] != room
    with viewer(api, room) as (a, host):
        assert host['host'] == host['id']
        assert host['state']['source']['kind'] == 'demo'
        assert not host['state']['playing']
        with viewer(api, room, 'Вова') as (b, guest):
            assert guest['host'] == host['id'] != guest['id']
            members = read(a, 'members')['members']
            assert members == guest['members']
            assert [x['name'] for x in members] == ['Оля', 'Вова']
            assert all(not x['mic'] and 'token' not in x for x in members)
            assert guest['token'] != host['token']
            a.close()
            assert read(b, 'members')['host'] == guest['id']


def test_shared_clock_join_seek_pause_and_stale_control(api):
    import time
    room = api.post('/api/rooms').json()['id']
    with viewer(api, room) as (a, host):
        film = host['state']['source']['id']
        send(a, type='control', source=film, position=42, playing=True)
        state = read(a, 'state')
        assert state['playing'] and state['position'] >= 42
        time.sleep(.045)
        with viewer(api, room, 'Вова') as (b, guest):
            read(a, 'members')
            assert guest['state']['position'] >= 42.035
            send(b, type='control', source=film, position=8.75, playing=False)
            paused = read(a, 'state')
            assert not paused['playing'] and paused['position'] == 8.75
            assert read(b, 'state') == paused
            send(b, type='control', source='replaced', position=55, playing=True)
            send(b, type='control', source=film, position=-9, playing=True)
            send(b, type='control', source=film, position=1e300, playing=True)
            send(b, type='ping', echo=125)
            reply = read(b, 'state')
            assert reply.pop('echo') == 125 and reply == paused

def test_voice_only_in_same_room_while_mic_is_on(api):
    first, other = (api.post('/api/rooms').json()['id'] for _ in range(2))
    frame = bytes(range(160)) * 4
    with viewer(api, first) as (a, host), viewer(api, first) as (b, _), viewer(api, other) as (c, _):
        read(a, 'members')
        a.send(frame)  # disabled
        send(a, type='mic', on=True)
        assert read(b, 'members')['members'][0]['mic']
        read(a, 'members')
        a.send(b'invalid frame')
        a.send(frame)
        assert b.recv(timeout=2) == bytes([host['id']]) + frame
        send(a, type='mic', on=False)
        read(a, 'members')  # no voice loopback
        assert not read(b, 'members')['members'][0]['mic']
        a.send(frame)
        send(a, type='ping', echo=1)
        read(a, 'state')
        for ws in b, c:
            send(ws, type='ping', echo=2)
            read(ws, 'state')

def test_profile_chat_history_and_rename(api):
    room = api.post('/api/rooms').json()['id']
    with viewer(api, room) as (a, host):
        send(a, type='rename', name='  Мой зал   ')
        assert read(a, 'members')['title'] == 'Мой зал'
        send(a, type='profile', name='  Иван    П. ', icon=4)
        assert read(a, 'members')['members'][0]['name'] == 'Иван П.'
        a.send('bad json')
        send(a, type='chat', text='  ')
        send(a, type='chat', text='  Привет!   ', name='fake', icon=0)
        message = read(a, 'chat')
        assert message['name'] == 'Иван П.' and message['icon'] == 4
        assert message['text'] == 'Привет!'
        with viewer(api, room) as (b, guest):
            assert guest['history'] == [message]
            assert guest['title'] == 'Мой зал'
            read(a, 'members')
            send(b, type='rename', name='Чужой зал')
            send(b, type='chat', text='Фильм!')
            assert read(a, 'chat') == read(b, 'chat')

def test_film_only_host_publishes_seekable_bytes(api):
    from urllib.parse import quote
    room = api.post('/api/rooms').json()['id']
    clip = b'\0\0\0\x18ftypisom' + bytes(range(128))
    with viewer(api, room) as (a, host), viewer(api, room) as (b, guest):
        def upload(who, data):
            return api.put('/api/film', content=data, headers={
                'Authorization': 'Bearer ' + who['token'],
                'X-Title': quote('Снег'), 'Content-Type': 'video/mp4'})
        read(a, 'members')
        assert upload(guest, clip).status_code == 403
        assert upload(host, b'<script>bad</script>').status_code == 415
        assert upload(host, clip).status_code == 201
        new = read(b, 'state')
        assert read(a, 'state') == new
        assert not new['playing'] and new['position'] == 0
        assert new['source']['title'] == 'Снег'
        src = new['source']['src']
        reply = api.get(src, headers={'Range': 'bytes=8-20'})
        assert reply.status_code == 206 and reply.content == clip[8:21]
        assert reply.headers['content-type'] == 'video/mp4'
        send(b, type='demo')
        send(b, type='ping', echo=1)
        assert read(b, 'state')['source']['src'] == src
        send(a, type='demo')
        assert read(b, 'state')['source']['kind'] == 'demo'
        assert api.get(src).status_code == 404

@contextmanager
def stalled_upload(api, host):
    import socket
    origin = api.headers['Origin']
    address = (api.base_url.host, api.base_url.port)
    with socket.create_connection(address, timeout=2) as sock, sock.makefile('rb') as response:
        sock.sendall((f'PUT /api/film HTTP/1.1\r\nHost: {address[0]}:{address[1]}\r\n'
                      f'Origin: {origin}\r\nAuthorization: Bearer {host["token"]}\r\n'
                      'Content-Type: video/mp4\r\nContent-Length: 128\r\n'
                      'Expect: 100-continue\r\n\r\n').encode())
        # A 100 response fences the reservation before we disconnect the host.
        assert response.readline().startswith(b'HTTP/1.1 100 ')
        assert response.readline() == b'\r\n'
        yield sock, response


def test_host_leave_interrupts_stalled_upload(api):
    room = api.post('/api/rooms').json()['id']
    with viewer(api, room) as (a, host), viewer(api, room) as (b, guest):
        read(a, 'members')
        with stalled_upload(api, host) as (_, response):
            send(a, type='link_check', url='https://cdn.example.org/movie.mp4')
            assert read(a, 'link_error')['reason'] == 'busy'
            a.close()
            assert read(b, 'members')['host'] == guest['id']
            send(b, type='link', url='https://cdn.example.org/next.mp4')
            assert read(b, 'state')['source']['kind'] == 'link'
            assert response.readline().startswith(b'HTTP/1.1 403 ')


def test_origin_unknown_and_full_rooms(api):
    import pytest
    from contextlib import ExitStack
    from websockets.exceptions import ConnectionClosed, InvalidStatus
    from websockets.sync.client import connect

    assert api.post('/api/rooms', headers={'Origin': 'https://other.invalid'}).status_code == 403
    with pytest.raises(InvalidStatus):
        connect(api.headers['Origin'].replace('http:', 'ws:') + '/live', origin='https://other.invalid', proxy=None)
    with pytest.raises(ConnectionClosed) as exc, viewer(api, 'no-such-room'):
        pass
    assert exc.value.rcvd.code == 4404
    room = api.post('/api/rooms').json()['id']
    with ExitStack() as stack:
        for i in range(8):
            stack.enter_context(viewer(api, room, str(i)))
        with pytest.raises(ConnectionClosed) as exc, viewer(api, room):
            pass
        assert exc.value.rcvd.code == 4409


def test_extra_trailer_and_caption_choice(api):
    room = api.post('/api/rooms').json()['id']
    with viewer(api, room) as (a, host):
        send(a, type='trailer')
        res = read(a, 'state')['source']
        assert res['kind'] == 'trailer' and res['id'] != host['state']['source']['id']
        assert api.get(res['src'], headers={'Range':'bytes=0-31'}).status_code == 206
        send(a, type='demo')
        assert read(a, 'state')['source']['kind'] == 'demo'
        assert api.get('/static/ru.vtt').text.startswith('WEBVTT')

def test_playback_after_empty_pause_and_explicit_rejoin(api):
    room=api.post('/api/rooms').json()['id']
    with viewer(api,room) as (a,info):
        send(a,type='control',source=info['state']['source']['id'],position=85,playing=True)
        assert read(a,'state')['playing']
    with viewer(api,room) as (b,info):
        assert info['state']['position']>=85
        assert not info['state']['playing']
        assert info['host']==info['id']


def test_only_host_publishes_link_and_newcomers_follow(api):
    url = 'https://cdn.example.org/path/My%20film.mp4?exp=70&token=A%2Fb%3D'
    room = api.post('/api/rooms').json()['id']
    with viewer(api, room) as (a, host), viewer(api, room) as (b, guest):
        read(a, 'members')
        send(b, type='link', url=url)
        assert read(b, 'link_error')['reason'] == 'host'
        send(a, type='link', url=url, title='<b>bad</b>', id='bogus')
        state = read(a, 'state')
        assert state == read(b, 'state')
        source = state['source']
        assert source['src'] == url and source['title'] == 'My film'
        assert source['kind'] == 'link' and source['format'] == 'video'
        assert source['id'] not in ['bogus', 'sintel']
        assert state['playing'] and 0 <= state['position'] < 1
        send(b, type='control', source=source['id'], position=20, playing=True)
        read(b, 'state')
        assert read(a, 'state')['playing']
        with viewer(api, room) as (_, newcomer):
            assert newcomer['state']['source'] == source
            assert newcomer['state']['position'] >= 20
            assert newcomer['state']['playing']


def test_link_preflight_does_not_change_room_or_fetch_media(api):
    url = 'https://movie.example.org/Афиша/Кино%20вместе.M3U8?sig=keep%3D%26x'
    room=api.post('/api/rooms').json()['id']
    with viewer(api,room) as (ws,info):
        send(ws,type='link_check',url=url)
        checked=read(ws,'link_ready')['source']
        assert checked['format']=='hls' and checked['src']==url
        assert checked['title']=='Кино вместе'
        send(ws,type='ping',echo=1)
        assert read(ws,'state')['source']==info['state']['source']
        send(ws,type='link',url=url)
        assert read(ws,'state')['source']['format']=='hls'
        send(ws,type='link_check',url='https://cdn.example.org/watch?id=7')
        assert read(ws,'link_ready')['source']['format']=='video'
        send(ws,type='link_check',url='https://cdn.example.org/a.WEBM')
        assert read(ws,'link_ready')['source']['title']=='a'


def test_reject_unsafe_links_before_broadcast(api):
    room=api.post('/api/rooms').json()['id']
    with viewer(api,room) as (a,info), viewer(api,room) as (b,guest):
        read(a,'members')
        for url in (None, '', ['https://video.example.org'], 'javascript:alert(1)',
                    'file:///tmp/local.mp4', 'http://host.example.org/a.mp4', 'https://',
                    'https://localhost/a.mp4','https://user:pw@files.example.org/v',
                    'https://localhost.localdomain/a','https://server.local/movie.webm',
                    'https://10.0.0.1/v','https://127.1/a','https://[::1]/a',
                    'https://192.168.10.8/movie.mp4', 'https://cdn.example.org:bad/a',
                    'https://cdn.example.org/a\\b', 'https://site.example.org/\na',
                    'https://site.example.org/movie.mp4#t=50', 'https://[invalid',
                    'https://site.example.org/'+('b'*3100)):
            send(a, type='link',url=url)
            assert read(a,'link_error')['reason']=='url',url
        send(b,type='ping',echo=1)
        assert read(b,'state')['source']==info['state']['source']


def test_playhead_reports_are_individual_not_room_controls(api):
    first = api.post('/api/rooms').json()['id']
    other = api.post('/api/rooms').json()['id']
    with viewer(api, first) as (a, host), viewer(api, first) as (b, guest), viewer(api, other) as (c, _):
        read(a, 'members')
        # The sender supplies neither a trusted member ID nor the room clock.
        send(b, type='progress', id=host['id'], source='sintel', revision=0,
             position=3723, mode='paused')
        # A ping on the same connection fences the report before we inspect other sockets.
        send(b, type='ping', echo=2)
        assert read(b, 'state')['echo'] == 2
        send(a, type='ping', echo=1)
        reported = read(a, 'progress')
        assert reported == {'type': 'progress', 'id': guest['id'], 'source': 'sintel',
                            'revision': 0, 'position': 3723, 'mode': 'paused'}
        for socket in (a, b, c):
            if socket is not a:
                send(socket, type='ping', echo=1)
            status = read(socket, 'state')
            assert status['position'] == 0 and not status['playing'] and status['revision'] == 0


def test_playhead_rejects_stale_or_invalid_samples(api):
    room = api.post('/api/rooms').json()['id']
    with viewer(api, room) as (a, host), viewer(api, room) as (b, _):
        read(a, 'members')
        send(a, type='trailer')
        read(a, 'state')
        state = read(b, 'state')
        sample = dict(type='progress', source=state['source']['id'], revision=state['revision'],
                      position=31, mode='playing')
        for change in ({'source': 'sintel'}, {'revision': 0}, {'revision': True},
                       {'position': -1}, {'position': 999999999}, {'position': True},
                       {'position': '31'}, {'position': None}, {'mode': ['invalid']},
                       {'mode': '<svg>'}, {'mode': 'pending'}):
            send(a, **{**sample, **change})
        send(a, **sample)
        packet = read(b, 'progress')
        assert packet == {**sample, 'id': host['id']}
        send(a, type='ping', echo=3)
        assert read(a, 'state')['echo'] == 3
        send(b, type='ping', echo=4)
        assert read(b, 'state')['echo'] == 4
