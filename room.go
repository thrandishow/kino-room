package main

import (
	"encoding/json"
	"fmt"
	"net/url"
	"regexp"
	"slices"
	"strings"
	"sync/atomic"
	"time"
	"unicode"
	"unicode/utf8"
)

const capacity = 8

type event map[string]any

type source struct {
	Kind   string `json:"kind"`
	ID     string `json:"id"`
	Title  string `json:"title"`
	Src    string `json:"src"`
	Format string `json:"format,omitempty"`
	MIME   string `json:"mime,omitempty"`
	Size   int64  `json:"size,omitempty"`
}

var demo = source{Kind: "demo", ID: "sintel", Title: "Синтел", Src: "/static/sintel.mp4"}
var trailer = source{Kind: "trailer", ID: "preview", Title: "Синтел · Трейлер", Src: "/static/trailer.mp4"}

func clean(value any, limit int, fallback string) string {
	s, _ := value.(string)
	runes := []rune(strings.Join(strings.Fields(s), " "))
	if len(runes) == 0 {
		return fallback
	}
	return string(runes[:min(limit, len(runes))])
}

var domain = regexp.MustCompile(`^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$`)
var extension = regexp.MustCompile(`(?i)\.(mp4|webm|m4v|m3u8)$`)

// Validate without resolving, fetching or re-encoding a signed URL.
func linkedMovie(raw string) (source, bool) {
	if raw == "" || utf8.RuneCountInString(raw) > 3000 || strings.ContainsAny(raw, " #\\") || strings.IndexFunc(raw, func(r rune) bool { return !unicode.IsPrint(r) }) != -1 {
		return source{}, false
	}
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || u.User != nil || strings.HasSuffix(u.Host, ":") || (u.Port() != "" && u.Port() != "443") {
		return source{}, false
	}
	host := strings.ToLower(u.Hostname())
	if len(host) > 253 || !domain.MatchString(host) || strings.IndexFunc(u.Host, func(r rune) bool { return r > 127 }) >= 0 {
		return source{}, false
	}
	switch host[strings.LastIndexByte(host, '.')+1:] {
	case "localhost", "localdomain", "local", "lan", "internal", "home", "arpa":
		return source{}, false
	}
	path := u.EscapedPath()
	name, err := url.PathUnescape(path[strings.LastIndexByte(path, '/')+1:])
	if err != nil {
		return source{}, false
	}
	format := "video"
	if strings.HasSuffix(strings.ToLower(name), ".m3u8") {
		format = "hls"
	}
	return source{Kind: "link", ID: randomID(18), Title: clean(extension.ReplaceAllString(name, ""), 100, "Видео по ссылке"), Src: raw, Format: format}, true
}

type frame struct {
	data   []byte
	binary bool
}

// The hub serializes room mutations. Immutable frames are queued here;
// only the connection's writer goroutine touches its socket's data writes.
type member struct {
	ID           int    `json:"id"`
	Name         string `json:"name"`
	Icon         int    `json:"icon"`
	Mic          bool   `json:"mic"`
	token        string
	queue        chan frame
	overflow     atomic.Bool
	nextProgress time.Time
}

func (p *member) offer(f frame, expendable bool) {
	if expendable && len(p.queue) >= 12 {
		return
	}
	select {
	case p.queue <- f:
	default:
		if !expendable {
			p.overflow.Store(true)
		}
	}
}

func encoded(e event) frame {
	// Only server-built maps of primitives, sources and public member fields.
	b, err := json.Marshal(e)
	if err != nil {
		panic(err)
	}
	return frame{data: b}
}

func (p *member) send(e event) { p.offer(encoded(e), false) }

// Members are ordered by arrival, independently of their reusable slot IDs.
type room struct {
	members            []*member
	title              string
	history            []event
	source             source
	playing            bool
	position           float64
	revision           int64
	anchor, emptySince time.Time
	file               *movie
	pending            *upload
}

func newRoom(now time.Time) *room {
	return &room{title: "Домашний зал", source: demo, emptySince: now, anchor: now, history: []event{}}
}

func (r *room) host() *member {
	if len(r.members) == 0 {
		return nil
	}
	return r.members[0]
}

func (r *room) roster(kind string) event {
	e := event{"type": kind, "title": r.title, "members": r.members}
	if p := r.host(); p != nil {
		e["host"] = p.ID
	}
	return e
}

func (r *room) broadcast(e event, except *member) {
	f := encoded(e)
	for _, p := range r.members {
		if p != except {
			p.offer(f, e["type"] == "progress")
		}
	}
}

func (r *room) audio(p *member, b []byte) {
	if !p.Mic || len(b) != 640 {
		return
	}
	f := frame{data: append([]byte{byte(p.ID)}, b...), binary: true}
	for _, peer := range r.members {
		if peer != p {
			peer.offer(f, true)
		}
	}
}

func (r *room) at(now time.Time) float64 {
	if r.playing {
		return r.position + now.Sub(r.anchor).Seconds()
	}
	return r.position
}

func (r *room) state(now time.Time) event {
	return event{"source": r.source, "playing": r.playing, "position": r.at(now), "revision": r.revision}
}

func (r *room) clock(pos float64, playing bool, now time.Time) {
	r.position, r.playing, r.anchor = pos, playing, now
	r.revision++
	e := r.state(now)
	e["type"] = "state"
	r.broadcast(e, nil)
}

func (r *room) selectMovie(src source, file *movie, play bool, now time.Time) {
	if r.file != nil {
		r.file.release()
	}
	r.source, r.file = src, file
	r.clock(0, play, now)
}

func integer(v any) (int64, bool) {
	n, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	i, err := n.Int64()
	return i, err == nil
}

func number(v any) (float64, bool) {
	n, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	x, err := n.Float64()
	return x, err == nil
}

func icon(v any, fallback int) int {
	i, ok := integer(v)
	if ok && i >= 0 && i < 6 {
		return int(i)
	}
	return fallback
}

func (r *room) join(data event) *member {
	var taken [capacity + 1]bool
	for _, m := range r.members {
		taken[m.ID] = true
	}
	id := 1
	for taken[id] {
		id++
	}
	p := &member{ID: id, Name: clean(data["name"], 24, fmt.Sprintf("Гость %d", id)), Icon: icon(data["icon"], (id-1)%6), token: randomID(24), queue: make(chan frame, 64)}
	r.members = append(r.members, p)
	hello := r.roster("welcome")
	hello["id"] = id
	hello["token"] = p.token
	hello["state"] = r.state(time.Now())
	hello["history"] = r.history
	p.send(hello)
	r.broadcast(r.roster("members"), p)
	return p
}

func (r *room) leave(p *member) {
	i := slices.Index(r.members, p)
	if i < 0 {
		return
	}
	if i == 0 && r.pending != nil {
		r.pending.interrupt()
		r.pending = nil
	}
	r.members = slices.Delete(r.members, i, i+1)
	if len(r.members) == 0 {
		now := time.Now()
		r.clock(r.at(now), false, now)
		r.emptySince = now
		return
	}
	r.broadcast(r.roster("members"), nil)
}

func (r *room) handle(p *member, e event, now time.Time) {
	kind, _ := e["type"].(string)
	switch kind {
	case "control":
		pos, ok := number(e["position"])
		playing, valid := e["playing"].(bool)
		if e["source"] == r.source.ID && ok && valid && pos >= 0 && pos <= 604800 {
			r.clock(pos, playing, now)
		}
	case "progress":
		r.progress(p, e, now)
	case "mic":
		if on, ok := e["on"].(bool); ok {
			p.Mic = on
			r.broadcast(r.roster("members"), nil)
		}
	case "demo", "trailer":
		if r.host() != p || r.pending != nil {
			return
		}
		src := demo
		if kind == "trailer" {
			src = trailer
		}
		r.selectMovie(src, nil, false, now)
	case "link", "link_check":
		if r.host() != p {
			p.send(event{"type": "link_error", "reason": "host"})
			return
		}
		if r.pending != nil {
			p.send(event{"type": "link_error", "reason": "busy"})
			return
		}
		raw, _ := e["url"].(string)
		src, ok := linkedMovie(raw)
		if !ok {
			p.send(event{"type": "link_error", "reason": "url"})
			return
		}
		if kind == "link_check" {
			p.send(event{"type": "link_ready", "source": src})
			return
		}
		r.selectMovie(src, nil, true, now)
	case "rename":
		if r.host() == p {
			r.title = clean(e["name"], 36, r.title)
			r.broadcast(r.roster("members"), nil)
		}
	case "profile":
		p.Name = clean(e["name"], 24, p.Name)
		p.Icon = icon(e["icon"], p.Icon)
		r.broadcast(r.roster("members"), nil)
	case "chat":
		text := clean(e["text"], 500, "")
		if text == "" {
			return
		}
		msg := event{"type": "chat", "name": p.Name, "icon": p.Icon, "text": text, "time": now.UnixMilli()}
		if len(r.history) == 80 {
			r.history = slices.Delete(r.history, 0, 1)
		}
		r.history = append(r.history, msg)
		r.broadcast(msg, nil)
	case "ping":
		if echo, ok := number(e["echo"]); ok && echo >= 0 && echo < 1e15 {
			reply := r.state(now)
			reply["type"] = "state"
			reply["echo"] = echo
			p.send(reply)
		}
	}
}

func (r *room) progress(p *member, e event, now time.Time) {
	revision, ok := integer(e["revision"])
	if !ok || revision != r.revision || e["source"] != r.source.ID || now.Before(p.nextProgress) {
		return
	}
	mode, _ := e["mode"].(string)
	switch mode {
	case "pending":
		if e["position"] != nil {
			return
		}
	case "playing", "buffering", "paused":
		pos, ok := integer(e["position"])
		if !ok || pos < 0 || pos > 604800 {
			return
		}
	default:
		return
	}
	p.nextProgress = now.Add(150 * time.Millisecond)
	r.broadcast(event{"type": "progress", "id": p.ID, "source": r.source.ID, "revision": revision, "mode": mode, "position": e["position"]}, p)
}
