package main

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync"

	"github.com/andybalholm/brotli"
)

// Only these reviewed, self-contained CPA builds may be split. The hash covers
// the original upstream document, before any session-specific script is added.
// A different build keeps the original inline representation until reviewed.
const cpaPanel = "63930daf9177d0796772922d5192db6db75cada7b6415b529a4a21c0fb5e675a"

var panelBuild = map[int]string{
	1: cpaPanel,
	2: "e1848b897b2621befd5eee57de0881a51a41dc29ff9a22174b617ab3cdc07695",
	6: cpaPanel,
	8: "4cbea3ba9404586a39e1e7483ef5318c1741e61796ac34c4a445bc10017f7b29",
}

const panelPrefix = "/_oaei/panel/"

type staticPart struct {
	mime    string
	raw, br []byte
}
type panelBundle struct {
	shell []byte
	parts map[string]staticPart
}
type panelStore struct {
	// Bound by panelBuild. Serialize the three one-time compression jobs.
	mu      sync.Mutex
	bundles map[string]*panelBundle
}

func digest(b []byte) string { return fmt.Sprintf("%x", sha256.Sum256(b)) }

func packPanel(original []byte) *panelBundle {
	shell := original
	parts := make(map[string]staticPart)
	for _, x := range []struct{ start, end, ext, mime, link string }{
		{`<script type="module" crossorigin>`, "</script>", "js", "application/javascript; charset=utf-8", `<script type="module" crossorigin src="%s"></script>`},
		{`<style rel="stylesheet" crossorigin>`, "</style>", "css", "text/css; charset=utf-8", `<link rel="stylesheet" crossorigin href="%s">`},
	} {
		prefix, after, found := bytes.Cut(shell, []byte(x.start))
		if !found {
			return nil
		}
		body, suffix, found := bytes.Cut(after, []byte(x.end))
		if !found || len(body) == 0 {
			return nil
		}
		name := panelPrefix + digest(body) + "." + x.ext
		var compressed bytes.Buffer
		writer := brotli.NewWriterLevel(&compressed, 6)
		if _, err := writer.Write(body); err != nil {
			return nil
		}
		if writer.Close() != nil {
			return nil
		}
		parts[name] = staticPart{x.mime, bytes.Clone(body), compressed.Bytes()}
		shell = bytes.Join([][]byte{prefix, []byte(fmt.Sprintf(x.link, name)), suffix}, nil)
	}
	return &panelBundle{shell, parts}
}

func (p *panelStore) prepare(n int, html []byte) []byte {
	build := panelBuild[n]
	if build == "" || digest(html) != build {
		return html
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.bundles == nil {
		p.bundles = make(map[string]*panelBundle)
	}
	if p.bundles[build] == nil {
		bundle := packPanel(html)
		if bundle == nil {
			return html
		}
		p.bundles[build] = bundle
	}
	return p.bundles[build].shell
}

func (p *panelStore) current(n int) *panelBundle {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.bundles[panelBuild[n]]
}

// Serve immutable bytes only after verifying the host-only child session.
// The nonce, grant and account never enter the bundle or its cache key.
func (p *panelStore) serve(w http.ResponseWriter, r *http.Request, g group) {
	bundle := p.current(g.N)
	if bundle == nil || r.Method != "GET" || r.Header.Get("Sec-Fetch-Site") == "cross-site" {
		denied(w, 403)
		return
	}
	part, ok := bundle.parts[r.URL.Path]
	if !ok {
		denied(w, 404)
		return
	}
	w.Header().Set("Content-Type", part.mime)
	w.Header().Set("Vary", "Accept-Encoding")
	w.Header().Set("Cache-Control", "private, max-age=604800, immutable")
	for _, enc := range strings.Split(r.Header.Get("Accept-Encoding"), ",") {
		if strings.TrimSpace(enc) == "br" {
			w.Header().Set("Content-Encoding", "br")
			w.Write(part.br)
			return
		}
	}
	w.Write(part.raw)
}

// The inner LTS application needs the same shell, without sign-in injection.
// Keep the original iframe URL, including the application's session selector.
func (s *service) ltsFrame(w http.ResponseWriter, r *http.Request, g group) {
	if g.N != 8 || r.Method != "GET" || r.Header.Get("Sec-Fetch-Dest") != "iframe" || r.Header.Get("Sec-Fetch-Site") != "same-origin" {
		denied(w, 403)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("X-Frame-Options", "SAMEORIGIN")
	if bundle := s.panels.current(8); bundle != nil {
		w.Write(bundle.shell)
		return
	}
	// A new, unrecognized release still uses the native document.
	res, err := s.upstream(r.Context(), g, "/management.html", nil, "")
	if err != nil {
		denied(w, 502)
		return
	}
	defer res.Body.Close()
	if res.StatusCode != 200 || !strings.HasPrefix(res.Header.Get("Content-Type"), "text/html") {
		denied(w, 502)
		return
	}
	if csp := res.Header.Get("Content-Security-Policy"); csp != "" {
		w.Header().Set("Content-Security-Policy", csp)
	}
	io.Copy(w, res.Body)
}
