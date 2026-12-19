"""Two independent browser profiles, no real microphone or user browser data."""
import time
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright, expect


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chromium',args=['--use-fake-device-for-media-stream', '--mute-audio'])
        yield browser
        browser.close()


@pytest.fixture
def pages(browser, base_url):
    errors = []
    contexts = []

    def tab(url=base_url, width=1280):
        context = browser.new_context(viewport={'width': width, 'height': 850},
                                      permissions=['microphone'])
        contexts.append(context)
        page = context.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.set_default_timeout(6000)
        assert page.goto(url).status == 200
        page.wait_for_selector('body[data-status="online"]')
        return page

    yield tab
    for ctx in reversed(contexts):
        ctx.close()
    assert not errors


def eventually(page, expr, seconds=7):
    deadline = time.monotonic() + seconds
    while not page.evaluate(expr):
        if time.monotonic() > deadline:
            pytest.fail(f"{expr} not true: {page.locator('body').inner_text()[:320]}")
        page.wait_for_timeout(40)


def test_shared_player(pages):
    a = pages()
    assert '#' in a.url
    eventually(a, 'document.querySelector("video").duration > 40')
    a.click('#play')
    eventually(a, 'document.querySelector("video").currentTime > 0.4')
    b = pages(a.url, width=390)
    expect(a.locator('#members > li')).to_have_count(2)
    eventually(b, 'document.querySelector("video").readyState >= 2')
    if b.eval_on_selector('video', 'v=>v.paused'):
        b.click('#mainPlay')
    eventually(b, '!document.querySelector("video").paused')
    b.locator('#seek').press('Home')
    b.locator('#seek').press('ArrowRight')
    eventually(a, 'document.querySelector("video").currentTime >= 4.9')
    a.click('#play')
    eventually(b, 'document.querySelector("video").paused')
    delta = abs(a.eval_on_selector('video', 'v=>v.currentTime') - b.eval_on_selector('video', 'v=>v.currentTime'))
    print('pause delta (s):', delta)
    assert delta < .25
    assert b.evaluate('document.documentElement.scrollWidth <= innerWidth')
    a.click('#invite')
    expect(a.locator('#shareUrl')).to_have_value(a.url)

def test_real_voice_both_ways_and_release(pages):
    a=pages()
    b=pages(a.url, width=390)
    # Use the real output tap attached to the gain node, not just the UI or WS.
    for p in (a,b):
        p.click('#audioSettings')
        expect(p.locator('#voiceVolume')).to_be_visible(timeout=2000)
        p.click('#close')
        expect(p.locator('#mic')).to_have_attribute('aria-pressed','false')
    a.click('#mic')
    eventually(a,'document.querySelector("#mic").getAttribute("aria-pressed")==="true"')
    expect(b.locator('#members .active')).to_have_count(1)
    eventually(b,'document.querySelector("#voiceMeter").value > .002')
    print('a→b audio peak', b.locator('#voiceMeter').evaluate('e=>e.value'))
    b.click('#mic')
    eventually(a,'document.querySelector("#voiceMeter").value > .002')
    print('b→a audio peak', a.locator('#voiceMeter').evaluate('e=>e.value'))
    b.click('#listen')
    eventually(b,'document.querySelector("#voiceMeter").value == 0')
    a.click('#mic')
    b.click('#mic')
    for p in (a,b):
        expect(p.locator('#members .active')).to_have_count(0)
        eventually(p,'document.querySelector("#voiceMeter").value === 0')

def test_chat_profile_and_rejoin(pages):
    a=pages()
    b=pages(a.url, width=375)
    a.click('#rename')
    a.fill('#nameField','Кино в субботу',timeout=2000)
    a.locator('#nameField').press('Enter')
    expect(b.locator('#roomName')).to_have_text('Кино в субботу')
    b.click('#profile')
    b.fill('#nickname','Зритель')
    b.locator('#faces button').nth(3).click()
    b.locator('#nickname').press('Enter')
    expect(a.locator('#members')).to_contain_text('Зритель')
    a.click('#collapse')
    expect(a.locator('#chatBody')).to_be_hidden()
    b.fill('#message','<b>Привет</b>')
    b.click('#send')
    a.click('#collapse')
    expect(a.locator('#messages p')).to_have_text('<b>Привет</b>')
    b.reload()
    expect(b.locator('#messages p')).to_have_text('<b>Привет</b>')
    expect(b.locator('#members')).to_contain_text('Зритель')
    b.click('#profile')
    b.click('#leave')
    expect(a.locator('#members > li')).to_have_count(1)

def test_select_real_movie_and_stream_upload(pages):
    a=pages()
    b=pages(a.url)
    expect(b.locator('#choose')).to_be_hidden()
    a.click('#choose')
    expect(a.locator('#file')).to_be_attached(timeout=1500)
    a.set_input_files('#file', {'name': 'сломано.mp4','mimeType':'video/mp4','buffer':b'not a movie'})
    expect(a.locator('#fileError')).to_be_visible(timeout=3000)
    expect(b.locator('#filmTitle')).to_have_text('Синтел')
    demo=Path(__file__).resolve().parents[1] / 'static' / 'trailer.mp4'
    a.set_input_files('#file', str(demo))
    expect(a.locator('#publish')).to_be_enabled()
    a.click('#publish')
    expect(b.locator('#filmTitle')).to_have_text('trailer',timeout=12000)
    eventually(b, 'document.querySelector("video").duration>50 && document.querySelector("video").duration<55')
    assert '/media/' in b.eval_on_selector('video','e=>e.currentSrc')
    b.click('#mainPlay')
    eventually(b, 'document.querySelector("video").currentTime > .4')
    b.click('#play')
    a.click('#choose')
    a.click('#demo')
    eventually(b,'document.querySelector("video").duration > 880')
    expect(b.locator('#captions')).to_be_visible()
    b.click('#captions')
    assert b.eval_on_selector('video','e=>e.textTracks[0].mode') == 'disabled'

def test_first_visit_distinguishes_people_and_mic_starts_off(pages):
    a=pages()
    b=pages(a.url)
    expect(a.locator('#members > li')).to_have_count(2)
    names = a.locator('#members .who').all_text_contents()
    assert len({n.removesuffix(' (вы)') for n in names})==2
    for p in (a,b):
        expect(p.locator('#mic')).to_have_attribute('aria-pressed','false')
        expect(p.locator('#listen')).to_have_attribute('aria-pressed','false')
        assert p.locator('#members .face').first.get_attribute('style') != p.locator('#members .face').last.get_attribute('style')
        assert not p.locator('#members .active').count()

def test_film_and_voice_together_guest_exit(pages):
    a=pages()
    b=pages(a.url, width=360)
    eventually(a,'document.querySelector("video").duration>880')
    b.click('#mic')
    eventually(b,'document.querySelector("#mic").getAttribute("aria-pressed")==="true"',12)
    a.click('#mainPlay')
    eventually(a,'!document.querySelector("video").paused && document.querySelector("#voiceMeter").value > .002')
    eventually(b,'!document.querySelector("video").paused && document.querySelector("video").currentTime>.4')
    a.click('#mute')
    eventually(a,'document.querySelector("video").muted && document.querySelector("#voiceMeter").value > .002')
    b.click('#profile')
    b.click('#leave')
    expect(a.locator('#members > li')).to_have_count(1)
    expect(b.locator('#mic')).to_have_attribute('aria-pressed','false')
    eventually(a,'!document.querySelector("video").paused && document.querySelector("#voiceMeter").value === 0')

def test_first_click_while_video_is_loading(pages):
    p=pages()
    # Use the same DOM player, reloading the real movie in the same event tick
    # as a click, before loadedmetadata has fired.
    old=p.evaluate('''()=>{ const v=document.querySelector('video'); v.load();
           const before=v.readyState;document.querySelector('#play').click();return before}''')
    assert old==0
    eventually(p,'document.querySelector("video").currentTime > .1',4)


def test_link_embedded_player_and_consent(pages, base_url):
    url = 'https://media.example.org/Вечер.mp4?expires=1200&sig=aa%2Fbb'
    from urllib.parse import quote
    address = quote(url, safe=':/?=&%')
    host = pages()
    guest = pages(host.url, width=390)
    requested = []

    def serve(route):
        # Forward to the real range-capable server, including its response headers.
        requested.append(route.request.url)
        assert 'referer' not in route.request.headers
        response = route.fetch(url=base_url + '/static/trailer.mp4')
        route.fulfill(response=response)

    for p in (host, guest):
        p.route('https://media.example.org/**', serve)
    guest_requests = []
    guest.on('request', lambda req: guest_requests.append(req.url) if 'media.example.org' in req.url else None)
    host.click('#choose')
    host.fill('#filmUrl', url,timeout=1600)
    host.locator('#filmUrl').press('Enter')
    expect(host.locator('#modal')).not_to_be_visible(timeout=9000)
    expect(guest.locator('#filmTitle')).to_have_text('Вечер')
    expect(guest.locator('#acceptLink')).to_be_visible()
    assert guest_requests == []
    eventually(host,'document.querySelector("video").currentTime > .25')
    guest.click('#acceptLink')
    eventually(guest,'document.querySelector("video").currentTime > .1')
    assert guest_requests and requested and set(requested)=={address}
    for p in (host, guest):
        assert p.eval_on_selector('video','e=>e.duration >50 && e.duration < 55')
        assert 'sig=' not in p.locator('body').inner_text()
    host.locator('#seek').press('ArrowRight')
    eventually(guest,'document.querySelector("video").currentTime > 5')
    guest.click('#play')
    eventually(host,'document.querySelector("video").paused')
    delta = abs(host.eval_on_selector('video','e=>e.currentTime')-guest.eval_on_selector('video','e=>e.currentTime'))
    assert delta < .25
    print('link: shared MP4, guest opt-in, pause delta:', delta)
    assert guest.evaluate('document.documentElement.scrollWidth <= innerWidth')
    host.click('#choose')
    host.click('#demo')
    eventually(guest,'document.querySelector("video").duration>880')


@pytest.mark.parametrize('gesture', ['mouse', 'touch', 'Space'])
def test_consent_does_not_follow_a_source_switch(pages, api, base_url, gesture):
    from conftest import viewer, send
    room = api.post('/api/rooms').json()['id']
    with viewer(api, room) as (host, _):
        guest = pages(base_url + '/#' + room, width=360)
        requested = []

        def serve(route):
            requested.append(route.request.url)
            route.fulfill(response=route.fetch(url=base_url + '/static/trailer.mp4'))

        guest.route('https://*.example.org/**', serve)
        send(host, type='link', url='https://one.example.org/movie.mp4')
        expect(guest.locator('#externalDomain')).to_have_text('one.example.org')
        old = guest.wait_for_selector('#acceptLink')
        if gesture == 'mouse':
            old.hover()
            guest.mouse.down()
        elif gesture == 'touch':
            # Split a real Chromium tap across two WebSocket state messages.
            cdp = guest.context.new_cdp_session(guest)
            cdp.send('Emulation.setTouchEmulationEnabled', {'enabled': True})
            rect = old.bounding_box()
            center = {'x': rect['x'] + rect['width']/2, 'y': rect['y'] + rect['height']/2}
            cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [center]})
        else:
            old.focus()
            guest.keyboard.down('Space')

        second = 'https://two.example.org/movie.mp4'
        send(host, type='link', url=second)
        expect(guest.locator('#externalDomain')).to_have_text('two.example.org')
        if gesture == 'mouse':
            guest.mouse.up()
        elif gesture == 'touch':
            cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        else:
            guest.keyboard.up('Space')
        assert not guest.locator('video').get_attribute('src')
        old.evaluate('button => button.click()')  # A delayed activation targeting the old button.
        assert not guest.locator('video').get_attribute('src')
        assert not old.evaluate('button => button.isConnected')
        assert requested == []
        if gesture == 'touch':
            cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [center]})
            cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        else:
            guest.locator('#acceptLink').press('Space')
        eventually(guest, 'document.querySelector("video").currentTime > .1')
        assert set(requested) == {second}


def test_mobile_consent_shows_entire_hostname(pages, api, base_url):
    from conftest import viewer, send
    room = api.post('/api/rooms').json()['id']
    domain = ('w' * 63 + '.') * 3 + 'w' * 57 + '.org'
    with viewer(api, room) as (host, _):
        guest = pages(base_url + '/#' + room, width=320)
        send(host, type='link', url=f'https://{domain}/movie.mp4')
        expect(guest.locator('#externalDomain')).to_have_text(domain)
        assert guest.locator('#externalDomain').evaluate('e => e.scrollWidth <= e.clientWidth')
        assert guest.locator('#externalPrompt').evaluate('''e => e.scrollHeight <= e.clientHeight
            && e.scrollWidth <= e.clientWidth && e.clientHeight <= e.parentElement.clientHeight''')
        assert guest.evaluate('document.documentElement.scrollWidth <= innerWidth')
        expect(guest.locator('#acceptLink')).to_be_in_viewport(ratio=1)


def test_invalid_link_keeps_current_film_and_allows_retry(pages):
    p=pages(width=375)
    p.click('#choose')
    p.fill('#filmUrl','https://localhost/not-a-movie.mp4')
    p.click('#openUrl')
    expect(p.locator('#urlError')).to_contain_text('HTTPS')
    p.route('https://movies.example.org/**',lambda route:route.fulfill(status=200,content_type='text/html',body='<html><title>A page, not video</title></html>'))
    p.fill('#filmUrl','https://movies.example.org/watch')
    p.click('#openUrl')
    expect(p.locator('#urlError')).to_contain_text('прямая ссылка')
    expect(p.locator('#openUrl')).to_be_enabled()
    assert p.evaluate('document.querySelector("dialog").scrollWidth <= document.querySelector("dialog").clientWidth')
    p.click('#close')
    expect(p.locator('#filmTitle')).to_have_text('Синтел')
    assert p.eval_on_selector('video','e=>e.duration>880')


def test_hls_vod_plays_through_same_controls(pages, tmp_path):
    import shutil
    import subprocess
    ffmpeg=shutil.which('ffmpeg')
    if not ffmpeg:
        pytest.skip('ffmpeg required to generate local HLS fixture')
    clip = Path(__file__).resolve().parents[1] / 'static' / 'trailer.mp4'
    subprocess.run([ffmpeg,'-nostdin','-v','error','-i',str(clip),'-t','22','-c','copy',
                    '-hls_time','3','-hls_playlist_type','vod','-hls_list_size','0',
                    '-f','hls','test.m3u8'],cwd=tmp_path,check=True,timeout=25)
    received=[]
    def share(route):
        from urllib.parse import urlsplit
        path = tmp_path / Path(urlsplit(route.request.url).path).name
        received.append(path.name)
        mime = 'application/vnd.apple.mpegurl' if path.suffix=='.m3u8' else 'video/mp2t'
        route.fulfill(path=path,content_type=mime,headers={'Access-Control-Allow-Origin':'*'})
    a=pages()
    b=pages(a.url)
    for p in (a,b):
        p.route('https://stream.example.org/**', share)
    a.click('#choose')
    a.fill('#filmUrl','https://stream.example.org/test.m3u8?x=1')
    a.click('#openUrl')
    expect(b.locator('#acceptLink')).to_be_visible(timeout=7000)
    b.click('#acceptLink')
    for p in (a,b):
        eventually(p,'document.querySelector("video").currentTime>.25 && document.querySelector("video").duration>18')
    # Exercise the MediaSource path too; plain Safari fallback alone isn't enough.
    for p in (a,b):
        assert p.eval_on_selector('video', 'e=>e.currentSrc.startsWith("blob:")')
    assert any(n.endswith('.ts') for n in received)
    a.locator('#seek').press('ArrowRight')
    eventually(b,'document.querySelector("video").currentTime>5')
    b.click('#play')
    eventually(a,'document.querySelector("video").paused')
    a.click('#choose')
    a.click('#trailer')
    for p in (a,b):
        eventually(p,'document.querySelector("video").duration > 50')
