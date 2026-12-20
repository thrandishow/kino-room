package main

import (
	"encoding/json"
	"testing"
	"time"
)

func drain(p *member) []event {
	var out []event
	for len(p.queue) > 0 {
		f := <-p.queue
		if f.binary {
			continue
		}
		var e event
		if err := json.Unmarshal(f.data, &e); err != nil {
			panic(err)
		}
		out = append(out, e)
	}
	return out
}

func TestPruneOnlyIdleRooms(t *testing.T) {
	now := time.Now()
	h := newHub("")
	h.rooms["idle"] = newRoom(now.Add(-2 * time.Hour))
	h.rooms["new"] = newRoom(now)
	h.rooms["active"] = newRoom(now.Add(-4 * time.Hour))
	h.rooms["active"].join(nil)
	h.prune(now)
	if len(h.rooms) != 2 || h.rooms["idle"] != nil {
		t.Fatal("wrong rooms expired")
	}
}

func TestPlayheadBurstDoesNotBlockControl(t *testing.T) {
	now := time.Now()
	r := newRoom(now)
	a := r.join(nil)
	b := r.join(nil)
	drain(b)
	sample := event{"type": "progress", "source": "sintel", "revision": json.Number("0"), "mode": "playing", "position": json.Number("55")}
	for range 80 {
		r.handle(a, sample, now)
	}
	r.handle(a, event{"type": "control", "source": "sintel", "position": json.Number("9"), "playing": false}, now)
	sample["revision"] = json.Number("1")
	sample["position"] = nil
	sample["mode"] = "pending"
	r.handle(a, sample, now.Add(time.Second/4))
	got := drain(b)
	if len(got) != 3 || got[0]["type"] != "progress" || got[1]["type"] != "state" || got[2]["mode"] != "pending" || got[2]["position"] != nil {
		t.Fatalf("got %v", got)
	}
}

func TestSlowViewerControlPriority(t *testing.T) {
	now := time.Now()
	r := newRoom(now)
	slow := r.join(nil)
	for range capacity - 1 {
		r.join(nil)
	}
	for _, p := range r.members {
		drain(p)
	}
	for range 10 {
		now = now.Add(time.Second / 4)
		for _, p := range r.members[1:] {
			r.handle(p, event{"type": "progress", "source": "sintel", "revision": json.Number("0"), "mode": "playing", "position": json.Number("5")}, now)
		}
		for _, p := range r.members[1:] {
			if len(drain(p)) != capacity-2 {
				t.Fatal("lost progress for fast viewer")
			}
		}
	}
	for _, pos := range []string{"2.5", "42"} {
		r.handle(r.members[1], event{"type": "control", "source": "sintel", "position": json.Number(pos), "playing": false}, now)
	}
	got := drain(slow)
	n := len(got)
	if n < 3 || got[0]["type"] != "progress" || got[n-2]["position"] != 2.5 || got[n-1]["position"] != float64(42) || got[n-1]["playing"] != false {
		t.Fatal("slow viewer lost controls")
	}
}
