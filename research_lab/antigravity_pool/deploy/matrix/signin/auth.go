package main

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"net/http"
	"regexp"
	"strings"
	"sync"
	"time"

	"golang.org/x/crypto/bcrypt"
)

// The portal cookie never leaves its host. A separate, host-only cookie on
// each application refers back to this login. Revoking the login closes all.
const (
	portalCookie    = "__Host-oaei-portal"
	childCookie     = "__Host-oaei-site"
	accountPath     = "/_oaei/auth"
	enterPath       = "/_oaei/enter"
	accountLifetime = 24 * time.Hour
)

//go:embed login.html
var loginHTML string
var usernamePattern = regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,47}$")

type loginRecord struct {
	user  string
	until time.Time
}
type loginWindow struct {
	count int
	until time.Time
}
type sessions struct {
	sync.Mutex
	users  map[string]string
	checks chan struct{}
	logins map[string]loginRecord
	rates  map[string]loginWindow
	dummy  string
}

func newSessions(users map[string]string) *sessions {
	a := &sessions{users: users, checks: make(chan struct{}, 3), logins: make(map[string]loginRecord), rates: make(map[string]loginWindow)}
	for user, h := range users {
		cost, err := bcrypt.Cost([]byte(h))
		if !usernamePattern.MatchString(user) || err != nil || cost < 11 || cost > 14 {
			panic("invalid account database")
		}
		a.dummy = h
	}
	return a
}
func (a *sessions) allow(ip string) bool {
	if ip == "" || len(ip) > 64 {
		return false
	}
	a.Lock()
	defer a.Unlock()
	now := time.Now()
	for k, v := range a.rates {
		if now.After(v.until) {
			delete(a.rates, k)
		}
	}
	w, ok := a.rates[ip]
	if !ok {
		if len(a.rates) >= 4096 {
			return false
		}
		w.until = now.Add(5 * time.Minute)
	}
	if w.count >= 12 {
		return false
	}
	w.count++
	a.rates[ip] = w
	return true
}
func (a *sessions) authenticate(user, password, ip string) (string, int) {
	if !a.allow(ip) {
		return "", 429
	}
	select {
	case a.checks <- struct{}{}:
		defer func() { <-a.checks }()
	default:
		return "", 429
	}
	h, found := a.users[user]
	if !found {
		h = a.dummy
	}
	if len(password) > 72 || bcrypt.CompareHashAndPassword([]byte(h), []byte(password)) != nil || !found {
		return "", 401
	}
	a.Lock()
	defer a.Unlock()
	now := time.Now()
	for i, v := range a.logins {
		if !v.until.After(now) {
			delete(a.logins, i)
		}
	}
	if len(a.logins) >= 4096 {
		return "", 503
	}
	id := nonce()
	a.logins[id] = loginRecord{user, now.Add(accountLifetime)}
	delete(a.rates, ip)
	return id, 200
}
func (a *sessions) lookup(id string) (string, bool) {
	a.Lock()
	defer a.Unlock()
	rec, ok := a.logins[id]
	if !ok || !rec.until.After(time.Now()) {
		delete(a.logins, id)
		return "", false
	}
	return rec.user, true
}
func (a *sessions) revoke(id string) { a.Lock(); delete(a.logins, id); a.Unlock() }

func formRequest(r *http.Request, fields ...string) bool {
	media, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || r.Method != "POST" || r.Header.Get("Origin") != navOrigin || media != "application/x-www-form-urlencoded" || r.ContentLength < 1 || r.ContentLength > 512 {
		return false
	}
	r.Body = http.MaxBytesReader(nil, r.Body, 512)
	if err := r.ParseForm(); err != nil || len(r.PostForm) != len(fields) {
		return false
	}
	for _, k := range fields {
		if len(r.PostForm[k]) != 1 || r.PostForm.Get(k) == "" {
			return false
		}
	}
	return true
}
func loginPage(w http.ResponseWriter, status int) {
	msg := map[int]string{401: "账号或密码不正确，请重试。", 429: "尝试次数过多，请稍后再试。", 503: "暂时无法登录，请稍后再试。"}[status]
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
	w.Header().Set("Referrer-Policy", "strict-origin")
	w.WriteHeader(status)
	io.WriteString(w, strings.Replace(loginHTML, "@@NOTICE@@", msg, 1))
}
func (s *service) portal(w http.ResponseWriter, r *http.Request) {
	id := cookieValue(r, portalCookie)
	user, active := s.sessions.lookup(id)
	if r.URL.Path == accountPath {
		if r.Method == "GET" {
			if active {
				goTo(w, "/")
			} else {
				loginPage(w, 200)
			}
			return
		}
		if !formRequest(r, "user", "password") || !navigation(r) {
			denied(w, 403)
			return
		}
		sid, status := s.sessions.authenticate(strings.TrimSpace(r.PostForm.Get("user")), r.PostForm.Get("password"), r.Header.Get("X-OAEI-Address"))
		if status != 200 {
			loginPage(w, status)
			return
		}
		if active {
			s.sessions.revoke(id)
		}
		http.SetCookie(w, &http.Cookie{Name: portalCookie, Value: sid, Path: "/", HttpOnly: true, Secure: true, MaxAge: int(accountLifetime.Seconds()), SameSite: http.SameSiteLaxMode})
		goTo(w, "/")
		return
	}
	if !active {
		if r.URL.Path == enterPath && navigation(r) {
			goTo(w, accountPath)
		} else {
			denied(w, 401)
		}
		return
	}
	switch r.URL.Path {
	case "/_oaei/who":
		if r.Method != "GET" || r.Header.Get("X-OAEI-Page") != "1" {
			denied(w, 403)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]string{"user": user})
	case "/_oaei/logout":
		if !formRequest(r, "action") || r.PostForm.Get("action") != "logout" {
			denied(w, 403)
			return
		}
		s.sessions.revoke(id)
		sessionCookie(w, portalCookie, "", -1)
		goTo(w, accountPath)
	case "/_oaei/copy":
		if r.Header.Get("X-OAEI-Copy") != "1" || !formRequest(r, "group", "field") {
			denied(w, 403)
			return
		}
		g, ok := s.byCode(r.PostForm.Get("group"))
		if !ok {
			denied(w, 403)
			return
		}
		var value string
		switch r.PostForm.Get("field") {
		case "key":
			value = g.Secret
		case "account":
			value = g.User
			if g.N == 17 {
				// This build uses password-only dashboard auth. Show the
				// authenticated portal identity, never a made-up local user.
				value = user
			}
		}
		if value == "" {
			denied(w, 400)
			return
		}
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		w.Header().Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
		w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
		io.WriteString(w, value)
	case enterPath:
		if !formRequest(r, "group") || !navigation(r) {
			denied(w, 403)
			return
		}
		g, ok := s.byCode(r.PostForm.Get("group"))
		if !ok {
			denied(w, 403)
			return
		}
		if s.pendingHTTPS[g.N] {
			denied(w, http.StatusServiceUnavailable)
			return
		}
		pass := s.issue(g, id, "handoff", time.Minute)
		if pass == "" {
			denied(w, 429)
			return
		}
		// Pass a single-use, application-bound ticket via POST. Never put it in a
		// URL, shared domain cookie, referrer, or the static navigation document.
		n := nonce()
		w.Header().Set("Referrer-Policy", "strict-origin")
		w.Header().Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action https://"+g.Host+"; script-src 'nonce-"+n+"'")
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		fmt.Fprintf(w, "<!doctype html><meta charset=utf-8><title>正在登录</title><p>正在打开 %s …</p><form method=post action=\"https://%s%s\"><input type=hidden name=group value=\"%s\"><input type=hidden name=ticket value=\"%s\"></form><script nonce=\"%s\">document.forms[0].submit()</script>", g.Code, g.Host, start, g.Code, pass, n)
	default:
		denied(w, 404)
	}
}
func (s *service) byCode(code string) (group, bool) {
	for _, g := range s.groups {
		if g.Code == code {
			return g, true
		}
	}
	return group{}, false
}

// Return the parent login only after verifying that this grant belongs to
// this exact host. The browser cannot assert a user or supply a device ID.
func (s *service) parent(g group, token, kind string, consume bool) string {
	s.mu.Lock()
	x, ok := s.grants[token]
	if !ok || x.host != g.Host || x.kind != kind || !x.until.After(time.Now()) {
		s.mu.Unlock()
		return ""
	}
	if consume {
		delete(s.grants, token)
	}
	s.mu.Unlock()
	if _, ok := s.sessions.lookup(x.sessionID); !ok {
		return ""
	}
	return x.sessionID
}
func (s *service) receive(w http.ResponseWriter, r *http.Request, g group) {
	if !navigation(r) || !formRequest(r, "group", "ticket") || r.PostForm.Get("group") != g.Code {
		denied(w, 403)
		return
	}
	id := s.parent(g, r.PostForm.Get("ticket"), "handoff", true)
	if id == "" {
		denied(w, 403)
		return
	}
	site := s.issue(g, id, "site", accountLifetime)
	entry := s.issue(g, id, "entry", time.Minute)
	if entry == "" || site == "" {
		denied(w, 429)
		return
	}
	sessionCookie(w, childCookie, site, int(accountLifetime.Seconds()))
	sessionCookie(w, entryCookie, entry, 60)
	goTo(w, finish)
}
func filteredCookies(r *http.Request) string {
	var allowed []string
	for _, c := range r.Cookies() {
		if !strings.HasPrefix(c.Name, "__Host-oaei-") {
			allowed = append(allowed, c.String())
		}
	}
	return strings.Join(allowed, "; ")
}
