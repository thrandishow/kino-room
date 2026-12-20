// Command kino-room serves one in-memory watch party registry and its browser client.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"
)

func main() {
	addr := flag.String("listen", "127.0.0.1:8765", "HTTP address; keep private behind the proxy")
	flag.Parse()
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, *addr); err != nil {
		log.Fatal(err)
	}
}

func run(ctx context.Context, address string) error {
	mux := http.NewServeMux()
	registerFrontend(mux)
	h := newHub(os.Getenv("FORWARDED_ALLOW_IPS"))
	h.register(mux)
	defer h.shutdown()
	server := &http.Server{Handler: mux, ReadHeaderTimeout: 8 * time.Second,
		IdleTimeout: 75 * time.Second, MaxHeaderBytes: 32 << 10}
	listener, err := net.Listen("tcp", address)
	if err != nil {
		return err
	}
	go h.sweep(ctx)
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	fmt.Printf("http://%s\n", listener.Addr())
	select {
	case err := <-done:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		return err
	case <-ctx.Done():
		h.shutdown()
		shutdown, cancel := context.WithTimeout(context.Background(), 8*time.Second)
		defer cancel()
		if err := server.Shutdown(shutdown); err != nil {
			return server.Close()
		}
		return nil
	}
}
