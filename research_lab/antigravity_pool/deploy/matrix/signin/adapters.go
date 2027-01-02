package main

import (
	"bytes"
	_ "embed"
	"encoding/json"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
)

//go:embed connect.js
var connect string
var scriptNonce = regexp.MustCompile("'nonce-([A-Za-z0-9+/=_-]+)'")
var heads = regexp.MustCompile("(?i)<head[^a-zA-Z>]*>")

// These upstreams authenticate each management request with a static secret.
// Submit a short-lived handle through the real application's login form.
// Only nginx's internal subrequest can exchange it for the appropriate header.
func (s *service) keyPanel(w http.ResponseWriter, r *http.Request, g group, sessionID string) bool {
	path := "/management.html"
	route := path
	if g.N == 3 {
		path = "/console"
		route = path
	}
	if g.N == 14 {
		path, route = "/", "/"
	}
	if g.N == 5 {
		route += "#/admin/connect"
	}
	res, err := s.upstream(r.Context(), g, path, nil, "")
	if err != nil {
		return false
	}
	defer res.Body.Close()
	if res.StatusCode != 200 || !strings.HasPrefix(res.Header.Get("Content-Type"), "text/html") {
		return false
	}
	const max = 12 << 20
	html, err := io.ReadAll(io.LimitReader(res.Body, max+1))
	if err != nil || len(html) > max || bytes.Contains(html, []byte(g.Secret)) {
		return false
	}
	if res.Header.Get("Content-Security-Policy") == "" && res.Header.Get("Set-Cookie") == "" {
		html = s.panels.prepare(g.N, html)
	}
	head := heads.FindIndex(html)
	if head == nil {
		return false
	}
	csp := res.Header.Get("Content-Security-Policy")
	attr := ""
	if csp != "" {
		// CPAMP emits a per-response CSP. Keep that policy and its original nonce.
		m := scriptNonce.FindStringSubmatch(csp)
		if len(m) != 2 {
			return false
		}
		attr = " nonce=\"" + m[1] + "\""
		w.Header().Set("Content-Security-Policy", csp)
	}
	id := s.issue(g, sessionID, "key", lifetime)
	if id == "" {
		return false
	}
	input, _ := json.Marshal(map[string]any{"key": id, "path": route, "n": g.N})
	script := "<script" + attr + ">(" + connect + ")(" + string(input) + ");</script>"
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Write(html[:head[1]])
	if g.N == 3 {
		d := metadata(3)
		if bundleFile.MatchString(d.Bundle) && bytes.Contains(html, []byte(d.Bundle)) {
			for _, asset := range d.Assets {
				if !bundleFile.MatchString(asset) {
					continue
				}
				rel := "modulepreload"
				if strings.HasSuffix(asset, ".css") {
					rel = `preload" as="style`
				}
				io.WriteString(w, `<link rel="`+rel+`" href="`+asset+`"`+attr+`>`)
			}
		}
	}
	// Resolve relative preload URLs against the real app root, even when
	// the speculative parser runs before history.replaceState.
	if g.N == 14 && !bytes.Contains(html, []byte("<base ")) {
		io.WriteString(w, "<base href=\"/\">")
	}
	if g.N == 9 && !bytes.Contains(html, []byte("<base ")) {
		io.WriteString(w, `<base href="/management.html">`)
	}
	io.WriteString(w, script)
	w.Write(html[head[1]:])
	return true
}

func setupBrowser(w http.ResponseWriter, path string, values map[string]string, session bool) bool {
	for _, v := range values {
		if v == "" {
			return false
		}
	}
	data, err := json.Marshal(values)
	if err != nil {
		return false
	}
	target, _ := json.Marshal(path)
	store := "localStorage"
	if session {
		store = "sessionStorage"
	}
	n := nonce()
	w.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'nonce-"+n+"'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	io.WriteString(w, "<!doctype html><meta charset=utf-8><title>正在登录</title><p>正在进入管理后台…</p>"+
		"<script nonce=\""+n+"\">(()=>{document.currentScript.remove();try{for(const [k,v] of Object.entries("+string(data)+"))"+store+".setItem(k,v); location.replace("+string(target)+")}catch{document.querySelector('p').textContent='浏览器未允许会话存储，请使用手动登录。'}})()</script>")
	return true
}
func goTo(w http.ResponseWriter, path string) bool {
	w.Header().Set("Location", path)
	w.WriteHeader(http.StatusSeeOther)
	return true
}
func (s *service) signin(w http.ResponseWriter, r *http.Request, g group, sessionID string) bool {
	switch g.N {
	case 1, 2, 3, 5, 6, 8, 9, 14:
		return s.keyPanel(w, r, g, sessionID)
	case 4, 13:
		id := s.issue(g, sessionID, "relay", lifetime)
		if id == "" {
			return false
		}
		sessionCookie(w, relayCookie, id, int(lifetime.Seconds()))
		return goTo(w, "/")

	}
	path := "/api/auth/login"
	form := map[string]string{"password": g.Secret}
	switch g.N {
	case 10, 11, 17:
	case 12:
		path = "/api/v1/auth/login"
		form["email"] = g.User
	case 15:
		path = "/api/login"
	case 16:
		path = "/web/auth/login"
		form["username"] = g.User
	default:
		return false
	}
	res, err := s.upstream(r.Context(), g, path, form, "")
	if err != nil {
		return false
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		return false
	}
	if g.N == 10 || g.N == 11 || g.N == 17 {
		const name = "auth_token"
		target := "/dashboard"
		if g.N == 10 || g.N == 17 {
			// OmniRoute immediately navigates away from /dashboard after hydration.
			target = "/home"
		}
		for _, c := range res.Cookies() {
			if c.Name != name || c.Value == "" || c.MaxAge < 0 || c.Value == g.Secret {
				continue
			}
			// An application cookie must never be shared by sibling dashboards.
			c.Path = "/"
			c.Domain = ""
			c.Secure = true
			c.HttpOnly = true
			c.SameSite = http.SameSiteLaxMode
			http.SetCookie(w, c)
			return goTo(w, target)
		}
		return false
	}
	var login struct {
		Success bool
		Token   string
		Data    struct {
			Access  string `json:"access_token"`
			Refresh string `json:"refresh_token"`
			Seconds int64  `json:"expires_in"`
			User    json.RawMessage
		}
	}
	if json.NewDecoder(io.LimitReader(res.Body, 256<<10)).Decode(&login) != nil {
		return false
	}
	if g.N == 12 {
		d := login.Data
		if len(d.User) == 0 || d.User[0] != '{' || d.Seconds < 1 || d.Seconds > 31536000 || bytes.Contains(d.User, []byte(g.Secret)) || d.Access == g.Secret || d.Refresh == g.Secret {
			return false
		}
		return setupBrowser(w, "/admin/dashboard", map[string]string{
			"auth_token": d.Access, "refresh_token": d.Refresh, "auth_user": string(d.User),
			"token_expires_at": strconv.FormatInt(time.Now().UnixMilli()+1000*d.Seconds, 10),
		}, false)
	}
	if !login.Success || login.Token == g.Secret {
		return false
	}
	target := "/"
	if g.N == 16 {
		target = "/admin-next/dashboard"
	}
	return setupBrowser(w, target, map[string]string{"authToken": login.Token}, false)
}
