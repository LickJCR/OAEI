package main

import (
	"bytes"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/andybalholm/brotli"
)

func TestPanelStaticOnly(t *testing.T) {
	html := []byte(`<head><script type="module" crossorigin>export default 1</script><style rel="stylesheet" crossorigin>body{color:black}</style></head>`)
	s := fixture()
	if got := s.panels.prepare(8, html); !bytes.Equal(got, html) || s.panels.current(8) != nil {
		t.Fatal("unreviewed document was split")
	}
	if packPanel(html[:30]) != nil {
		t.Fatal("accepted truncated document")
	}
	b := packPanel(html)
	if b == nil || len(b.parts) != 2 {
		t.Fatal("missing bundle")
	}
	s.panels.bundles = map[string]*panelBundle{panelBuild[8]: b}
	site := s.issue(s.groups[host(8)], "parent", "site", time.Minute)
	get := func(path string) *http.Request {
		r := s.request(8, path)
		r.AddCookie(&http.Cookie{Name: childCookie, Value: site})
		return r
	}
	for path, part := range b.parts {
		if !bytes.Contains(b.shell, []byte(path)) || bytes.Contains(b.shell, part.raw) || !bytes.Contains([]byte(path), []byte(digest(part.raw))) {
			t.Fatal("not content addressed")
		}
		s.send(t, s.request(8, path), 401)
		r := get(path)
		r.Host = host(1)
		s.send(t, r, 401)
		r = get(path)
		r.Header.Set("Sec-Fetch-Site", "cross-site")
		s.send(t, r, 403)
		for _, enc := range []string{"br, gzip", "identity", "br;q=0"} {
			r = get(path)
			r.Header.Set("Accept-Encoding", enc)
			w := httptest.NewRecorder()
			s.ServeHTTP(w, r)
			h := w.Header()
			if w.Code != 200 || h.Get("Cache-Control") != "private, max-age=604800, immutable" || h.Get("Vary") != "Accept-Encoding" || h.Get("Set-Cookie") != "" || h.Get("Content-Type") != part.mime {
				t.Fatal("invalid cache response")
			}
			var body io.Reader = w.Body
			if enc == "br, gzip" {
				if h.Get("Content-Encoding") != "br" {
					t.Fatal("missing Brotli")
				}
				body = brotli.NewReader(body)
			} else if h.Get("Content-Encoding") != "" {
				t.Fatal("unsupported encoding")
			}
			data, err := io.ReadAll(body)
			if err != nil || !bytes.Equal(data, part.raw) || !bytes.Contains(html, data) {
				t.Fatal("changed asset")
			}
		}
	}
	s.send(t, get(panelPrefix+"absent.js"), 404)
	frame := get("/_oaei/lts-frame")
	s.send(t, frame, 403)
	frame.Header.Set("Sec-Fetch-Dest", "iframe")
	s.send(t, frame, 403)
	frame.Header.Set("Sec-Fetch-Site", "same-origin")
	res := s.send(t, frame, 200)
	data, err := io.ReadAll(res.Body)
	if err != nil || !bytes.Equal(data, b.shell) || res.Header.Get("X-Frame-Options") != "SAMEORIGIN" {
		t.Fatal("frame must be an unmodified shell")
	}
	s.sessions.revoke("parent")
	for path := range b.parts {
		s.send(t, get(path), 401)
	}
	s.send(t, frame, 401)
}
