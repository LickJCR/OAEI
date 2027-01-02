// The service is private to the portal gateway. No browser selects a server,
// application credential, callback URL, upstream path or database filename.
package main

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"
)

const (
	domain      = "oaei.it.sc.cn"
	navOrigin   = "https://" + domain
	start       = "/_oaei/login"
	finish      = "/_oaei/continue"
	entryCookie = "__Host-oaei-start"
	relayCookie = "__Host-oaei-relay"
	lifetime    = 2 * time.Hour
	marker      = "oa1_"
)

type credential struct{ User, Secret string }
type config struct {
	PendingHTTPS []int
	Gate         string
	Groups       map[int]credential
	Users        map[string]string
}
type group struct {
	N          int
	Code, Host string
	credential
}

func code(n int) string {
	if n == 17 {
		return "AGY-04.02"
	}
	if n <= 7 {
		return fmt.Sprintf("AGY-01.%02d", n)
	}
	return fmt.Sprintf("AGY-%02d.01", n-6)
}
func known(n int) bool  { return n >= 1 && n <= 17 && n != 7 }
func host(n int) string { return strings.ReplaceAll(strings.ToLower(code(n)), ".", "-") + "." + domain }

type grant struct {
	host, sessionID, kind string
	until                 time.Time
}
type service struct {
	panels       panelStore
	pendingHTTPS map[int]bool
	gate         string
	sessions     *sessions
	groups       map[string]group
	mu           sync.Mutex
	grants       map[string]grant
	client       *http.Client
}

func nonce() string {
	var b [32]byte
	if _, err := rand.Read(b[:]); err != nil {
		panic("entropy unavailable")
	}
	return base64.RawURLEncoding.EncodeToString(b[:])
}
func newService(c config) *service {
	if len(c.Gate) != 64 || len(c.Groups) != 16 {
		panic("invalid inventory")
	}
	s := &service{sessions: newSessions(c.Users), gate: c.Gate, groups: map[string]group{}, grants: map[string]grant{}, client: &http.Client{
		Timeout: 12 * time.Second, Transport: &http.Transport{MaxIdleConnsPerHost: 2, IdleConnTimeout: 30 * time.Second, MaxResponseHeaderBytes: 64 << 10},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}
	s.pendingHTTPS = make(map[int]bool)
	for _, n := range c.PendingHTTPS {
		if !known(n) {
			panic("invalid pending group")
		}
		s.pendingHTTPS[n] = true
	}
	for i, v := range c.Groups {
		if !known(i) || len(v.Secret) < 8 || len(v.Secret) > 512 || strings.ContainsAny(v.Secret, "\r\n") {
			panic("invalid group")
		}
		s.groups[host(i)] = group{i, code(i), host(i), v}
	}
	return s
}
func (s *service) issue(g group, sessionID, kind string, ttl time.Duration) string {
	now := time.Now()
	s.mu.Lock()
	defer s.mu.Unlock()
	for id, v := range s.grants {
		if !v.until.After(now) {
			delete(s.grants, id)
		}
	}
	if len(s.grants) >= 4096 {
		return ""
	}
	id := marker + nonce()
	s.grants[id] = grant{g.Host, sessionID, kind, now.Add(ttl)}
	return id
}
func (s *service) valid(id string, g group, sessionID, kind string, consume bool) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	v, ok := s.grants[id]
	if !ok || v.host != g.Host || v.sessionID != sessionID || v.kind != kind || !v.until.After(time.Now()) {
		return false
	}
	if consume {
		delete(s.grants, id)
	}
	return true
}
func (s *service) upstream(ctx context.Context, g group, path string, body map[string]string, auth string) (*http.Response, error) {
	var in io.Reader
	method := "GET"
	if body != nil {
		method = "POST"
		b, _ := json.Marshal(body)
		in = strings.NewReader(string(b))
	}
	req, err := http.NewRequestWithContext(ctx, method, fmt.Sprintf("http://127.0.0.1:%d%s", 18500+g.N, path), in)
	if err != nil {
		return nil, errors.New("request")
	}
	req.Host = g.Host
	if path == "/" || path == "/console" || path == "/management.html" {
		req.Header.Set("Accept", "text/html,application/xhtml+xml,*/*;q=0.8")
	}
	req.Header.Set("Origin", "https://"+g.Host)
	req.Header.Set("X-Forwarded-Proto", "https")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if auth != "" {
		req.Header.Set("Authorization", auth)
	}
	res, err := s.client.Do(req)
	if err != nil {
		return nil, errors.New("transport")
	}
	if res.Header.Get("X-OAEI-Group") != g.Code {
		res.Body.Close()
		return nil, errors.New("unexpected group")
	}
	return res, nil
}
func sessionCookie(w http.ResponseWriter, name, value string, age int) {
	http.SetCookie(w, &http.Cookie{Name: name, Value: value, Path: "/", Secure: true, HttpOnly: true, SameSite: http.SameSiteStrictMode, MaxAge: age})
}
func cookieValue(r *http.Request, name string) string {
	items := r.CookiesNamed(name)
	if len(items) != 1 {
		return ""
	}
	return items[0].Value
}
func denied(w http.ResponseWriter, status int) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
	w.WriteHeader(status)
	io.WriteString(w, "<!doctype html><meta charset=utf-8><title>登录未完成</title><h2>登录未完成</h2><p>请返回导航页，登录 OAEI 后重新点击「一键登录」。</p><a href=\"https://oaei.it.sc.cn/\">返回测试组导航</a>")
}

func (s *service) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store, private")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("X-Frame-Options", "DENY")
	if subtle.ConstantTimeCompare([]byte(r.Header.Get("X-OAEI-Gate")), []byte(s.gate)) != 1 || r.URL.RawQuery != "" {
		denied(w, 403)
		return
	}
	check := r.URL.Path == "/resolve" && r.Header.Get("X-OAEI-Internal") == "check" && r.Method == "GET"
	if r.Host == domain {
		if r.URL.Path == start {
			denied(w, 403)
			return
		}
		if check {
			if _, ok := s.sessions.lookup(cookieValue(r, portalCookie)); !ok {
				w.WriteHeader(401)
				return
			}
			w.WriteHeader(204)
			return
		}
		s.portal(w, r)
		return
	}
	g, exists := s.groups[r.Host]
	if !exists {
		denied(w, 403)
		return
	}
	if r.URL.Path == start {
		s.receive(w, r, g)
		return
	}
	sessionID := s.parent(g, cookieValue(r, childCookie), "site", false)
	if sessionID == "" {
		denied(w, 401)
		return
	}
	if check {
		s.resolve(w, r, g, sessionID)
		return
	}
	if strings.HasPrefix(r.URL.Path, panelPrefix) {
		s.panels.serve(w, r, g)
		return
	}
	if r.URL.Path == "/_oaei/lts-frame" {
		s.ltsFrame(w, r, g)
		return
	}
	if r.URL.Path == "/compat" && r.Header.Get("X-OAEI-Internal") == "compat" {
		s.compat(w, r, g, sessionID)
		return
	}
	if r.Method != "GET" || r.URL.Path != finish || !navigation(r) || !s.valid(cookieValue(r, entryCookie), g, sessionID, "entry", true) {
		denied(w, 403)
		return
	}
	sessionCookie(w, entryCookie, "", -1)
	if !s.signin(w, r, g, sessionID) {
		denied(w, 502)
		log.Printf("%s login unavailable", g.Code)
		return
	}
	log.Printf("%s login issued", g.Code)
}
func navigation(r *http.Request) bool {
	mode := r.Header.Get("Sec-Fetch-Mode")
	dest := r.Header.Get("Sec-Fetch-Dest")
	site := r.Header.Get("Sec-Fetch-Site")
	return (mode == "" || mode == "navigate") && (dest == "" || dest == "document") && (site == "" || site == "same-site" || site == "same-origin")
}
func basic(g group) string {
	return "Basic " + base64.StdEncoding.EncodeToString([]byte(g.User+":"+g.Secret))
}

func (s *service) resolve(w http.ResponseWriter, r *http.Request, g group, sessionID string) {
	// This response is consumed only by nginx's internal auth_request location.
	// The actual application authenticates every relayed request normally.
	if r.Method != "GET" {
		w.WriteHeader(403)
		return
	}
	origin := r.Header.Get("Origin")
	site := r.Header.Get("Sec-Fetch-Site")
	uri, err := url.ParseRequestURI(r.Header.Get("X-OAEI-Path"))
	if err != nil || uri.IsAbs() || !strings.HasPrefix(uri.Path, "/") || strings.Contains(uri.Path, "..") || strings.Contains(uri.Path, "\\") || site == "cross-site" || (origin != "" && origin != "https://"+g.Host) {
		w.WriteHeader(403)
		return
	}
	// Forward only application cookies. The portal and site cookies must
	// never be visible to the upstream app, even on ordinary static requests.
	w.Header().Set("X-OAEI-Cookie", filteredCookies(r))
	if (g.N == 4 || g.N == 13) && cookieValue(r, relayCookie) != "" {
		if !s.valid(cookieValue(r, relayCookie), g, sessionID, "relay", false) {
			w.WriteHeader(403)
			return
		}
		if g.N == 4 {
			w.Header().Set("X-OAEI-Authorization", basic(g))
		} else {
			w.Header().Set("X-OAEI-Cookie", "magpie_web_3430="+g.Secret)
		}
	} else if strings.HasPrefix(r.Header.Get("Authorization"), "Bearer "+marker) {
		token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		if !ok || !allowedPath(g.N, uri.Path) || !s.valid(token, g, sessionID, "key", false) {
			w.WriteHeader(403)
			return
		}
		w.Header().Set("X-OAEI-Authorization", "Bearer "+g.Secret)
		if g.N == 14 && r.Header.Get("X-Api-Key") == token {
			w.Header().Set("X-OAEI-Api-Key", g.Secret)
		}
	}
	w.WriteHeader(204)
}
func allowedPath(n int, path string) bool {
	switch n {
	case 2:
		return strings.HasPrefix(path, "/usage-service/") || strings.HasPrefix(path, "/v0/management/")
	case 1, 5, 6, 8, 9:
		return strings.HasPrefix(path, "/v8/management/") || strings.HasPrefix(path, "/v0/management/")
	case 3:
		return strings.HasPrefix(path, "/console/api/")
	case 14:
		return strings.HasPrefix(path, "/api/")
	}
	return false
}

func main() {
	data, err := os.ReadFile("input.json")
	if err != nil {
		panic("missing startup inventory")
	}
	if os.Remove("input.json") != nil {
		panic("could not remove temporary inventory")
	}
	var cfg config
	if json.Unmarshal(data, &cfg) != nil || len(cfg.Users) == 0 {
		panic("invalid configuration")
	}
	clear(data)
	address := "127.0.0.1:18486"
	if os.Getenv("OAEI_STAGE") == "1" {
		address = "127.0.0.1:18487"
	}
	srv := &http.Server{Addr: address, Handler: newService(cfg), ReadHeaderTimeout: 4 * time.Second, ReadTimeout: 6 * time.Second, WriteTimeout: 25 * time.Second, IdleTimeout: 10 * time.Second, MaxHeaderBytes: 32 << 10, ErrorLog: log.New(io.Discard, "", 0)}
	if srv.ListenAndServe() != nil {
		log.Fatal("sign-in service stopped")
	}
}
