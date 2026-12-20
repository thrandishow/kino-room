package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/gorilla/websocket"
)

// One mutex protects the bounded registry, membership and playback state.
// Upload reads, file streaming and WebSocket I/O run outside this lock.
type hub struct {
	mu         sync.Mutex
	used       int64 // bytes reserved or held by selected/in-flight films
	rooms      map[string]*room
	sockets    map[*websocket.Conn]struct{}
	closed     bool
	proxy      string
	uploadIdle time.Duration
	writeWait  time.Duration
}

func newHub(proxy string) *hub {
	return &hub{rooms: make(map[string]*room), sockets: make(map[*websocket.Conn]struct{}), proxy: proxy, uploadIdle: 30 * time.Second, writeWait: 5 * time.Second}
}

func (h *hub) register(mux *http.ServeMux) {
	mux.HandleFunc("POST /api/rooms", h.sameOrigin(h.createRoom))
	mux.HandleFunc("GET /live", h.sameOrigin(h.live))
	mux.HandleFunc("PUT /api/film", h.sameOrigin(h.uploadFilm))
	mux.HandleFunc("GET /media/{id}", h.media)
}

func (h *hub) sameOrigin(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		ip, _, _ := net.SplitHostPort(r.RemoteAddr)
		scheme := "http"
		if r.TLS != nil || (h.proxy != "" && ip == h.proxy && r.Header.Get("X-Forwarded-Proto") == "https") {
			scheme = "https"
		}
		if r.Host == "" || len(r.Header.Values("Origin")) != 1 || r.Header.Get("Origin") != scheme+"://"+r.Host {
			reject(w, 403, "Недопустимый источник запроса")
			return
		}
		next(w, r)
	}
}

func reply(w http.ResponseWriter, code int, v event) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(v)
}

func reject(w http.ResponseWriter, code int, reason string) {
	w.Header().Set("Connection", "close")
	reply(w, code, event{"detail": reason})
}

func (h *hub) createRoom(w http.ResponseWriter, _ *http.Request) {
	h.mu.Lock()
	if h.closed || len(h.rooms) >= 128 {
		h.mu.Unlock()
		reject(w, 503, "Попробуйте позже")
		return
	}
	id := randomID(18)
	h.rooms[id] = newRoom(time.Now())
	h.mu.Unlock()
	reply(w, 201, event{"id": id})
}

func (h *hub) prune(now time.Time) {
	h.mu.Lock()
	defer h.mu.Unlock()
	for id, r := range h.rooms {
		if r.host() == nil && r.pending == nil && now.Sub(r.emptySince) >= 2*time.Hour {
			if r.file != nil {
				r.file.release()
			}
			delete(h.rooms, id)
		}
	}
}

func (h *hub) sweep(ctx context.Context) {
	ticker := time.NewTicker(time.Minute)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case now := <-ticker.C:
			h.prune(now)
		}
	}
}

func (h *hub) shutdown() {
	h.mu.Lock()
	if h.closed {
		h.mu.Unlock()
		return
	}
	h.closed = true
	var sockets []*websocket.Conn
	for c := range h.sockets {
		sockets = append(sockets, c)
	}
	for _, r := range h.rooms {
		if r.pending != nil {
			r.pending.interrupt()
			r.pending = nil
		}
		if r.file != nil {
			r.file.release()
			r.file = nil
		}
	}
	h.mu.Unlock()
	for _, c := range sockets {
		c.Close()
	}
}

func decode(b []byte, limit int) event {
	if len(b) > 4*limit || !utf8.Valid(b) || utf8.RuneCount(b) > limit {
		return nil
	}
	d := json.NewDecoder(bytes.NewReader(b))
	d.UseNumber()
	var e event
	if d.Decode(&e) != nil || d.Decode(new(any)) != io.EOF {
		return nil
	}
	return e
}

func closeCode(c *websocket.Conn, code int) {
	c.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(code, ""), time.Now().Add(time.Second))
}

func (h *hub) live(w http.ResponseWriter, req *http.Request) {
	up := websocket.Upgrader{HandshakeTimeout: 5 * time.Second}
	c, err := up.Upgrade(w, req, nil)
	if err != nil {
		return
	}
	defer c.Close()
	h.mu.Lock()
	if h.closed {
		h.mu.Unlock()
		return
	}
	h.sockets[c] = struct{}{}
	h.mu.Unlock()
	defer func() { h.mu.Lock(); delete(h.sockets, c); h.mu.Unlock() }()
	c.SetReadLimit(16384)
	if c.SetReadDeadline(time.Now().Add(8*time.Second)) != nil {
		return
	}
	kind, b, err := c.ReadMessage()
	e := decode(b, 1024)
	if err != nil || kind != websocket.TextMessage || e["type"] != "join" {
		closeCode(c, 4400)
		return
	}
	id, _ := e["room"].(string)
	h.mu.Lock()
	r := h.rooms[id]
	if r == nil || h.closed {
		h.mu.Unlock()
		closeCode(c, 4404)
		return
	}
	if len(r.members) >= capacity {
		h.mu.Unlock()
		closeCode(c, 4409)
		return
	}
	p := r.join(e)
	h.mu.Unlock()
	// Whichever side fails first releases the host role before closing the socket.
	done := make(chan struct{})
	finish := sync.OnceFunc(func() {
		h.mu.Lock()
		r.leave(p)
		close(done)
		h.mu.Unlock()
		c.Close()
	})
	defer finish()
	go func() { defer finish(); writeLoop(c, p, done, h.writeWait) }()
	reset := func(string) error { return c.SetReadDeadline(time.Now().Add(60 * time.Second)) }
	if reset("") != nil {
		return
	}
	c.SetPongHandler(reset)
	for {
		kind, b, err = c.ReadMessage()
		if err != nil {
			return
		}
		var msg event
		if kind == websocket.TextMessage {
			msg = decode(b, 4096)
			if msg == nil {
				continue
			}
		}
		h.mu.Lock()
		select {
		case <-done:
			h.mu.Unlock()
			return
		default:
		}
		if h.closed || p.overflow.Load() {
			h.mu.Unlock()
			return
		}
		if kind == websocket.BinaryMessage {
			r.audio(p, b)
		} else {
			r.handle(p, msg, time.Now())
		}
		h.mu.Unlock()
	}
}

func writeLoop(c *websocket.Conn, p *member, done <-chan struct{}, wait time.Duration) {
	ping := time.NewTicker(20 * time.Second)
	defer ping.Stop()
	for {
		select {
		case <-done:
			return
		case <-ping.C:
			if p.overflow.Load() || c.WriteControl(websocket.PingMessage, nil, time.Now().Add(wait)) != nil {
				return
			}
		case msg := <-p.queue:
			// A full queue already wakes the writer. After a lost update,
			// reconnect for a fresh roster instead of draining stale frames.
			if p.overflow.Load() {
				return
			}
			kind := websocket.TextMessage
			if msg.binary {
				kind = websocket.BinaryMessage
			}
			if c.SetWriteDeadline(time.Now().Add(wait)) != nil || c.WriteMessage(kind, msg.data) != nil {
				return
			}
		}
	}
}
