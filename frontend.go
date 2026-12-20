package main

import (
	"crypto/rand"
	"embed"
	"encoding/base64"
	"io"
	"net/http"
	"path"
	"strings"
	"time"
)

// Include only the files shipped with the player, never the project directory.
//
//go:embed web/index.html web/style.css web/icons.js web/player.js web/voice.js web/app.js web/social.js web/source.js web/links.js
//go:embed static/OFL.txt static/manrope-latin.woff2 static/manrope-ru.woff2 static/mark.svg static/microphone.js static/poster.jpg static/ru.vtt static/sintel.mp4 static/trailer.jpg static/trailer.mp4
//go:embed static/vendor/Apache-2.0.txt static/vendor/hls-1.7.5.min.mjs static/vendor/hls-LICENSE.txt
var assets embed.FS

func randomID(n int) string {
	b := make([]byte, n)
	rand.Read(b)
	return base64.RawURLEncoding.EncodeToString(b)
}

func buildPage() string {
	read := func(name string) string {
		data, err := assets.ReadFile("web/" + name)
		if err != nil {
			panic(err)
		}
		return string(data)
	}
	var client []string
	for _, name := range []string{"icons", "player", "voice", "app", "social", "source", "links"} {
		client = append(client, read(name+".js"))
	}
	return strings.NewReplacer("/* THEME */", read("style.css"), "/* CLIENT */", strings.Join(client, "\n")).Replace(read("index.html"))
}

func registerFrontend(mux *http.ServeMux) {
	page := buildPage()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		io.WriteString(w, "ok\n")
	})
	mux.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		nonce := randomID(18)
		h := w.Header()
		h.Set("Cache-Control", "no-store")
		h.Set("Content-Type", "text/html; charset=utf-8")
		h.Set("Referrer-Policy", "no-referrer")
		h.Set("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("Content-Security-Policy", "default-src 'self'; script-src 'self' 'nonce-"+nonce+"'; "+
			"style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss: https:; "+
			"media-src 'self' blob: https:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
		io.WriteString(w, strings.ReplaceAll(page, "__NONCE__", nonce))
	})
	mux.HandleFunc("GET /static/{file...}", staticFile)
}

// Minimal container images may not have a system MIME database.
var types = map[string]string{".js": "text/javascript", ".mjs": "text/javascript", ".woff2": "font/woff2", ".vtt": "text/vtt; charset=utf-8", ".mp4": "video/mp4", ".jpg": "image/jpeg", ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8"}

func staticFile(w http.ResponseWriter, r *http.Request) {
	name := r.PathValue("file")
	f, err := assets.Open("static/" + name)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer f.Close()
	content, ok := f.(io.ReadSeeker)
	if !ok {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Content-Type", types[path.Ext(name)])
	http.ServeContent(w, r, name, time.Time{}, content)
}
