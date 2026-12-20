package main

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/gorilla/websocket"
)

func testServer(t *testing.T, h *hub) *httptest.Server {
	t.Helper()
	mux := http.NewServeMux()
	h.register(mux)
	s := httptest.NewServer(mux)
	t.Cleanup(func() { h.shutdown(); s.Close() })
	return s
}

// An unbuffered connection lets synctest stop a real HTTP writer mid-response
// without relying on the size of the OS socket buffers or wall-clock sleeps.
type pipeListener chan net.Conn

func (l pipeListener) Accept() (net.Conn, error) {
	c, ok := <-l
	if !ok {
		return nil, net.ErrClosed
	}
	return c, nil
}
func (l pipeListener) Close() error   { close(l); return nil }
func (l pipeListener) Addr() net.Addr { return &net.TCPAddr{} }
func (l pipeListener) dial(context.Context, string, string) (net.Conn, error) {
	client, server := net.Pipe()
	l <- server
	return client, nil
}

func pipeServer(t *testing.T, h *hub) pipeListener {
	t.Helper()
	mux := http.NewServeMux()
	h.register(mux)
	l := make(pipeListener)
	s := &http.Server{Handler: mux}
	go s.Serve(l)
	t.Cleanup(func() { h.shutdown(); s.Close() })
	return l
}

func TestTrustOnlyConfiguredProxy(t *testing.T) {
	h := newHub("192.0.2.3")
	for _, tc := range []struct {
		addr, scheme string
		code         int
	}{{"192.0.2.3", "https", 201}, {"192.0.2.5", "https", 403}, {"192.0.2.5", "http", 201}} {
		w := httptest.NewRecorder()
		req := httptest.NewRequest("POST", "http://example.org/api/rooms", nil)
		req.RemoteAddr = tc.addr + ":3000"
		req.Header.Set("Origin", tc.scheme+"://example.org")
		req.Header.Set("X-Forwarded-Proto", "https")
		h.sameOrigin(h.createRoom)(w, req)
		if w.Code != tc.code {
			t.Fatal(tc, w.Code)
		}
	}
}
func TestWriterTimeoutTransfersHostWithoutReaderInput(t *testing.T) {
	h := newHub("")
	r := newRoom(time.Now())
	h.rooms["test"] = r
	h.writeWait = -time.Second // real deadline expires even if the peer sends nothing
	s := testServer(t, h)
	// With its reader waiting, the expired write alone must release the slot.
	c, _, err := websocket.DefaultDialer.Dial("ws"+strings.TrimPrefix(s.URL, "http")+"/live", http.Header{"Origin": {s.URL}})
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	if err = c.WriteJSON(event{"type": "join", "room": "test"}); err != nil {
		t.Fatal(err)
	}
	c.SetReadDeadline(time.Now().Add(2 * time.Second))
	_, _, err = c.ReadMessage()
	if err == nil {
		t.Fatal("expired write delivered")
	}
	if e, ok := err.(net.Error); ok && e.Timeout() {
		t.Fatal("connection not closed")
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if r.host() != nil {
		t.Fatal("host not released")
	}
	p := r.join(nil)
	r.handle(p, event{"type": "trailer"}, time.Now())
	if r.source.Kind != "trailer" {
		t.Fatal("new owner cannot select a film")
	}
}

func TestPromotionOverflowDisconnectsBeforeNextQueuedWrite(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		h := newHub("")
		r := newRoom(time.Now())
		h.rooms["test"] = r
		dialer := websocket.Dialer{NetDialContext: pipeServer(t, h).dial}
		send := func(c *websocket.Conn, e event) {
			t.Helper()
			if err := c.WriteJSON(e); err != nil {
				t.Fatal(err)
			}
		}
		read := func(c *websocket.Conn, kind string) event {
			t.Helper()
			c.SetReadDeadline(time.Now().Add(time.Second))
			var e event
			if err := c.ReadJSON(&e); err != nil || e["type"] != kind {
				t.Fatalf("want %s, got %v: %v", kind, e["type"], err)
			}
			return e
		}
		join := func() (*websocket.Conn, any) {
			t.Helper()
			c, _, err := dialer.Dial("ws://room/live", http.Header{"Origin": {"http://room"}})
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { c.Close() })
			send(c, event{"type": "join", "room": "test"})
			return c, read(c, "welcome")["id"]
		}

		join() // The original host never reads its next roster update.
		slow, slowID := join()
		time.Sleep(h.writeWait / 2) // stagger the two blocked writers' deadlines
		guest, guestID := join()
		send(guest, event{"type": "mic", "on": true})
		read(guest, "members")
		fill := func() {
			synctest.Wait()
			h.mu.Lock()
			q := r.members[1].queue
			h.mu.Unlock()
			for range cap(q) - len(q) {
				send(slow, event{"type": "ping", "echo": 1})
			}
			synctest.Wait()
		}
		fill()
		send(guest, event{"type": "progress", "source": "sintel", "revision": 0, "mode": "pending"})
		if err := guest.WriteMessage(websocket.BinaryMessage, make([]byte, 640)); err != nil {
			t.Fatal(err)
		}
		synctest.Wait()
		read(slow, "members") // guest joined
		read(slow, "members") // mic changed: shedding progress/audio did not evict us
		fill()

		// The original writer times out. The promotion cannot fit in slow's queue.
		time.Sleep(h.writeWait / 2)
		if read(guest, "members")["host"] != slowID {
			t.Fatal("writer timeout did not promote the next connected guest")
		}
		read(slow, "state") // finish only the ping reply already on the wire
		if _, _, err := slow.ReadMessage(); err == nil || os.IsTimeout(err) {
			t.Fatalf("lost promotion did not force a reconnect before the next queued write: %v", err)
		}
		if e := read(guest, "members"); e["host"] != guestID || len(e["members"].([]any)) != 1 {
			t.Fatal("overflow did not transfer host to the remaining guest")
		}
		send(guest, event{"type": "trailer"})
		if read(guest, "state")["source"].(map[string]any)["kind"] != "trailer" {
			t.Fatal("promoted guest cannot select a film")
		}
	})
}

func TestUploadIdleTimeoutReleasesHost(t *testing.T) {
	h := newHub("")
	r := newRoom(time.Now())
	h.rooms["test"] = r
	host := r.join(nil)
	h.uploadIdle = 150 * time.Millisecond
	s := testServer(t, h)
	addr := s.Listener.Addr().String()
	conn, err := net.DialTimeout("tcp", addr, 2*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	conn.SetDeadline(time.Now().Add(3 * time.Second))
	fmt.Fprintf(conn, "PUT /api/film HTTP/1.1\r\nHost: %s\r\nOrigin: %s\r\nAuthorization: %s\r\nContent-Type: video/mp4\r\nContent-Length: 128\r\n\r\n\x00\x00\x00\x18ftypisom", addr, s.URL, "Bearer "+host.token)
	resp, err := http.ReadResponse(bufio.NewReader(conn), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != 408 {
		t.Fatalf("status %d", resp.StatusCode)
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if r.pending != nil || h.used != 0 {
		t.Fatal("stalled upload leaked its reservation")
	}
}
func TestLateUploadCleanupCannotReleaseReplacement(t *testing.T) {
	h := newHub("")
	r := newRoom(time.Now())
	h.rooms["test"] = r
	a, b := r.join(nil), r.join(nil)
	start := func(p *member) *upload {
		t.Helper()
		req := httptest.NewRequest("PUT", "/api/film", bytes.NewReader(make([]byte, 128)))
		req.Header.Set("Authorization", "Bearer "+p.token)
		req.Header.Set("Content-Type", "video/mp4")
		u, code := h.reserve(req, http.NewResponseController(httptest.NewRecorder()))
		if code != 0 {
			t.Fatal(code)
		}
		return u
	}
	old := start(a)
	r.leave(a)
	next := start(b)
	if h.finishUpload(old, nil, source{}) {
		t.Fatal("stale upload published")
	}
	if r.pending != next || h.used != 128 {
		t.Fatal("old cleanup released current host")
	}
	r.handle(b, event{"type": "link_check", "url": "https://cdn.example.org/test.mp4"}, time.Now())
	got := drain(b)
	if got[len(got)-1]["reason"] != "busy" {
		t.Fatal("reservation lost")
	}
	h.finishUpload(next, nil, source{})
	if h.used != 0 {
		t.Fatal("reservation leaked")
	}
}

func uploadWebM(t *testing.T, client *http.Client, origin string, p *member, data []byte) {
	t.Helper()
	req, err := http.NewRequest("PUT", origin+"/api/film", bytes.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer "+p.token)
	req.Header.Set("Origin", origin)
	req.Header.Set("Content-Type", "video/webm")
	resp, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != 201 {
		t.Fatal(resp.StatusCode)
	}
}

func TestUploadWebMRangeAndReplace(t *testing.T) {
	h := newHub("")
	r := newRoom(time.Now())
	h.rooms["test"] = r
	p := r.join(nil)
	s := testServer(t, h)
	data := []byte("\x1aE\xdf\xa3webm-content")
	uploadWebM(t, s.Client(), s.URL, p, data)
	h.mu.Lock()
	src := r.source.Src
	h.mu.Unlock()
	req, _ := http.NewRequest("GET", s.URL+src, nil)
	req.Header.Set("Range", "bytes=0-5")
	resp, err := s.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	b, err := io.ReadAll(resp.Body)
	if err != nil || resp.StatusCode != 206 || !bytes.Equal(b, data[:6]) {
		t.Fatal("wrong range")
	}
	h.mu.Lock()
	r.handle(p, event{"type": "demo"}, time.Now())
	h.mu.Unlock()
	resp, err = s.Client().Get(s.URL + src)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != 404 {
		t.Fatal("superseded movie still available")
	}
}

func TestReplacedMovieRangeIdleTimeout(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		h := newHub("")
		r := newRoom(time.Now())
		h.rooms["test"] = r
		host := r.join(nil)
		pipes := pipeServer(t, h)
		client := &http.Client{Transport: &http.Transport{DialContext: pipes.dial}}
		data := bytes.Repeat([]byte("\x1aE\xdf\xa3webm-content"), 1<<14)
		uploadWebM(t, client, "http://room", host, data)
		h.mu.Lock()
		old, url := r.file, "http://room"+r.source.Src
		h.mu.Unlock()
		check := func(readers int, used int64) {
			t.Helper()
			h.mu.Lock()
			defer h.mu.Unlock()
			if old.refs != readers || h.used != used {
				t.Fatalf("refs=%d used=%d, want refs=%d used=%d", old.refs, h.used, readers, used)
			}
		}
		head, err := client.Head(url)
		if err != nil {
			t.Fatal(err)
		}
		head.Body.Close()
		if head.StatusCode != 200 || head.ContentLength != int64(len(data)) {
			t.Fatal("wrong HEAD response")
		}
		stalled, err := client.Get(url)
		if err != nil {
			t.Fatal(err)
		}
		defer stalled.Body.Close()
		// A second peer withholds its GET body. net/http may try to drain
		// that body inside the first response write, before sending any bytes.
		incomplete, err := pipes.dial(t.Context(), "", "")
		if err != nil {
			t.Fatal(err)
		}
		defer func() {
			incomplete.Close()
			time.Sleep(time.Second) // allow net/http's delayed close of an unread body
		}()
		if _, err := fmt.Fprintf(incomplete, "GET %s HTTP/1.1\r\nHost: room\r\nContent-Length: 1\r\n\r\n", url); err != nil {
			t.Fatal(err)
		}
		req, _ := http.NewRequest("GET", url, nil)
		req.Header.Set("Range", "bytes=7-")
		active, err := client.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer active.Body.Close()
		synctest.Wait()
		h.mu.Lock()
		r.handle(host, event{"type": "demo"}, time.Now())
		h.mu.Unlock()
		if stalled.StatusCode != 200 || active.StatusCode != 206 {
			t.Fatalf("GET: %d, range: %d", stalled.StatusCode, active.StatusCode)
		}
		check(3, int64(len(data)))

		// The range makes progress within each idle window, but outlives the first one.
		var got bytes.Buffer
		time.Sleep(20 * time.Second)
		if _, err := io.CopyN(&got, active.Body, 64<<10); err != nil {
			t.Fatal(err)
		}
		time.Sleep(20 * time.Second)
		synctest.Wait()
		check(1, old.size)
		if _, err := io.Copy(&got, active.Body); err != nil || !bytes.Equal(got.Bytes(), data[7:]) {
			t.Fatalf("wrong bytes from replaced movie: size=%d err=%v", got.Len(), err)
		}
		synctest.Wait()
		check(0, 0)
		if _, err := old.file.Stat(); !errors.Is(err, os.ErrClosed) {
			t.Fatalf("replaced file still open: %v", err)
		}
	})
}
