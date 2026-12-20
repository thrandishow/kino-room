package main

import (
	"crypto/subtle"
	"errors"
	"io"
	"net/http"
	"net/url"
	"os"
	"time"
)

const (
	maxMovie    int64 = 8 << 30
	totalBudget int64 = 24 << 30
	mediaIdle         = 30 * time.Second
)

// A reader keeps its own reference and its own seek offset even if the host
// replaces the film. Reference counts and quota are protected by hub.mu.
type movie struct {
	file *os.File
	hub  *hub
	refs int
	size int64
}

func (m *movie) release() {
	m.refs--
	if m.refs == 0 {
		m.file.Close()
		m.hub.used -= m.size
	}
}

// Expose only ResponseWriter so ServeContent's io.CopyN cannot bypass Write
// via ReaderFrom. Bound each stalled write, not the length of the movie.
type movieWriter struct {
	http.ResponseWriter
	control *http.ResponseController
}

func (w movieWriter) Write(b []byte) (int, error) {
	if err := w.control.SetWriteDeadline(time.Now().Add(mediaIdle)); err != nil {
		return 0, err
	}
	return w.ResponseWriter.Write(b)
}

func (h *hub) media(w http.ResponseWriter, req *http.Request) {
	id := req.PathValue("id")
	h.mu.Lock()
	var m *movie
	var mime string
	for _, r := range h.rooms {
		if r.file != nil && r.source.ID == id {
			m = r.file
			m.refs++
			mime = r.source.MIME
			break
		}
	}
	h.mu.Unlock()
	if m == nil {
		http.NotFound(w, req)
		return
	}
	defer func() { h.mu.Lock(); m.release(); h.mu.Unlock() }()
	// Cover headers and HEAD, plus net/http's automatic drain of any GET body
	// inside the first write. net/http resets the deadline after flushing.
	control := http.NewResponseController(w)
	deadline := time.Now().Add(mediaIdle)
	if control.SetWriteDeadline(deadline) != nil || (req.ContentLength != 0 && control.SetReadDeadline(deadline) != nil) {
		reject(w, 500, problems[500])
		return
	}
	headers := w.Header()
	headers.Set("Content-Type", mime)
	headers.Set("Cache-Control", "private, no-store")
	headers.Set("X-Content-Type-Options", "nosniff")
	headers.Set("Content-Security-Policy", "default-src 'none'; sandbox")
	headers.Set("Cross-Origin-Resource-Policy", "same-origin")
	http.ServeContent(movieWriter{w, control}, req, id, time.Time{}, io.NewSectionReader(m.file, 0, m.size))
}

type upload struct {
	room       *room
	size       int64
	controller *http.ResponseController
}

// Called under hub.mu. Wake a blocked read, but let the request finish any
// disk write and release only its own reservation. Never close its file here.
func (u *upload) interrupt() { u.controller.SetReadDeadline(time.Now()) }

func (h *hub) reserve(req *http.Request, controller *http.ResponseController) (*upload, int) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.closed || len(req.Header.Values("Authorization")) != 1 {
		return nil, 403
	}
	key := req.Header.Get("Authorization")
	var r *room
	for _, candidate := range h.rooms {
		owner := candidate.host()
		if owner != nil && subtle.ConstantTimeCompare([]byte(key), []byte("Bearer "+owner.token)) == 1 {
			r = candidate
			break
		}
	}
	if r == nil {
		return nil, 403
	}
	if r.pending != nil {
		return nil, 409
	}
	size := req.ContentLength
	if size < 0 || (size == 0 && req.Header.Get("Content-Length") == "") {
		return nil, 411
	}
	if size < 12 || size > maxMovie {
		return nil, 413
	}
	if h.used+size > totalBudget {
		return nil, 507
	}
	switch req.Header.Get("Content-Type") {
	case "video/mp4", "video/webm":
	default:
		return nil, 415
	}
	u := &upload{room: r, size: size, controller: controller}
	r.pending = u
	h.used += size
	return u, 0
}

func (h *hub) finishUpload(u *upload, f *os.File, src source) bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	current := u.room.pending == u
	if current {
		u.room.pending = nil
	}
	if !current || f == nil {
		h.used -= u.size
		return false
	}
	u.room.selectMovie(src, &movie{file: f, hub: h, refs: 1, size: u.size}, false, time.Now())
	return true
}

func (h *hub) receive(u *upload, req *http.Request, f *os.File) int {
	buf := make([]byte, 128<<10)
	var head [12]byte
	seen := 0
	for left := u.size; left > 0; {
		// Arming the next deadline and invalidating the upload are ordered: a
		// late deadline reset cannot undo a host disconnect.
		h.mu.Lock()
		if u.room.pending != u {
			h.mu.Unlock()
			return 403
		}
		err := u.controller.SetReadDeadline(time.Now().Add(h.uploadIdle))
		h.mu.Unlock()
		if err != nil {
			return 500
		}
		n, readErr := req.Body.Read(buf[:min(int64(len(buf)), left)])
		if n > 0 {
			if seen < len(head) {
				seen += copy(head[seen:], buf[:n])
				if seen == len(head) {
					match := string(head[4:8]) == "ftyp"
					if req.Header.Get("Content-Type") == "video/webm" {
						match = string(head[:4]) == "\x1aE\xdf\xa3"
					}
					if !match {
						return 415
					}
				}
			}
			if _, err := f.Write(buf[:n]); err != nil {
				return 507
			}
			left -= int64(n)
		}
		if readErr != nil {
			if errors.Is(readErr, io.EOF) && left == 0 {
				break
			}
			h.mu.Lock()
			departed := u.room.pending != u
			h.mu.Unlock()
			if departed {
				return 403
			}
			if os.IsTimeout(readErr) {
				return 408
			}
			return 400
		}
	}
	if err := f.Sync(); err != nil {
		return 507
	}
	return 0
}

var problems = map[int]string{
	400: "Файл загружен не полностью", 403: "Нужны права ведущего", 408: "Истекло время ожидания данных фильма",
	409: "Дождитесь окончания загрузки", 411: "Неизвестен размер файла", 413: "Поддерживаются фильмы до 8 ГиБ",
	415: "Выберите видео MP4 или WebM в соответствующем контейнере", 500: "Ошибка соединения", 507: "Недостаточно места для фильма",
}

func (h *hub) uploadFilm(w http.ResponseWriter, req *http.Request) {
	control := http.NewResponseController(w)
	u, code := h.reserve(req, control)
	if code != 0 {
		reject(w, code, problems[code])
		return
	}
	// The file is anonymous for its whole streaming lifetime on Linux and macOS.
	// It disappears on final close, including when the process exits abruptly.
	f, err := os.CreateTemp("", "kinoroom-*")
	if err != nil {
		h.finishUpload(u, nil, source{})
		reject(w, 507, problems[507])
		return
	}
	if err := os.Remove(f.Name()); err != nil {
		f.Close()
		os.Remove(f.Name())
		h.finishUpload(u, nil, source{})
		reject(w, 507, problems[507])
		return
	}
	code = h.receive(u, req, f)
	if code != 0 {
		f.Close()
		h.finishUpload(u, nil, source{})
		reject(w, code, problems[code])
		return
	}
	title, _ := url.PathUnescape(req.Header.Get("X-Title"))
	id := randomID(24)
	src := source{ID: id, Kind: "file", Title: clean(title, 100, "Мой фильм"), Src: "/media/" + id, MIME: req.Header.Get("Content-Type"), Size: u.size}
	if !h.finishUpload(u, f, src) {
		f.Close()
		reject(w, 403, problems[403])
		return
	}
	reply(w, 201, event{"id": id})
}
