package main

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func fixture() *service {
	c := config{Gate: strings.Repeat("a", 64), Groups: map[int]credential{}}
	for i := 1; i <= 17; i++ {
		if known(i) {
			c.Groups[i] = credential{"operator", fmt.Sprintf("test-secret-%02d", i)}
		}
	}
	s := newService(c)
	s.sessions.logins["parent"] = loginRecord{"operator", time.Now().Add(time.Hour)}
	return s
}

func (s *service) request(n int, path string) *http.Request {
	method, body := "GET", ""
	if path == start {
		method = "POST"
		body = "group=" + code(n) + "&ticket=" + s.issue(s.groups[host(n)], "parent", "handoff", time.Minute)
	}
	r := httptest.NewRequest(method, "https://"+host(n)+path, strings.NewReader(body))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	if path == "/resolve" {
		r.Header.Set("X-OAEI-Internal", "check")
		r.AddCookie(&http.Cookie{Name: childCookie, Value: s.issue(s.groups[host(n)], "parent", "site", time.Hour)})
	}
	r.Header.Set("X-OAEI-Gate", s.gate)
	if path == start {
		r.Header.Set("Origin", navOrigin)
		r.Header.Set("Sec-Fetch-Mode", "navigate")
		r.Header.Set("Sec-Fetch-Site", "same-site")
		r.Header.Set("Sec-Fetch-Dest", "document")
	}
	return r
}
func (s *service) send(t *testing.T, r *http.Request, want int) *http.Response {
	t.Helper()
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	if w.Code != want || !strings.Contains(w.Header().Get("Cache-Control"), "no-store") {
		t.Fatalf("got %d, want %d (or cacheable response)", w.Code, want)
	}
	if strings.Contains(w.Body.String(), "test-secret") || strings.Contains(w.Body.String(), s.gate) {
		t.Fatal("secret in response")
	}
	if r.URL.Path != "/resolve" && (strings.Contains(fmt.Sprint(w.Header()), "test-secret") || strings.Contains(fmt.Sprint(w.Header()), s.gate)) {
		t.Fatal("secret in headers")
	}
	return w.Result()
}
func TestStartBoundary(t *testing.T) {
	s := fixture()
	for _, alter := range []func(*http.Request){
		func(r *http.Request) { r.Host = host(7) }, func(r *http.Request) { r.Host = host(2) },
		func(r *http.Request) { r.Host = domain }, func(r *http.Request) { r.Method = "GET" },
		func(r *http.Request) { r.URL.RawQuery = "next=https://other.example/" },
		func(r *http.Request) { r.Header.Del("Content-Type") }, func(r *http.Request) { r.Header.Del("X-OAEI-Gate") },
		func(r *http.Request) { r.Header.Set("Origin", "null") }, func(r *http.Request) { r.Header.Del("Origin") },
		func(r *http.Request) { r.Header.Set("Origin", navOrigin+".invalid") },
		func(r *http.Request) { r.Header.Set("Sec-Fetch-Site", "cross-site") },
		func(r *http.Request) { r.Header.Set("Sec-Fetch-Dest", "iframe") },
		func(r *http.Request) { r.Header.Set("Sec-Fetch-Mode", "cors") },
		func(r *http.Request) {
			r.Body = io.NopCloser(strings.NewReader("group=" + code(1) + "&group=" + code(1)))
		},
		func(r *http.Request) { r.Body = io.NopCloser(strings.NewReader("group=" + code(1) + "&next=/")) },
	} {
		r := s.request(1, start)
		alter(r)
		s.send(t, r, 403)
	}
	for _, x := range s.grants {
		if x.kind != "handoff" {
			t.Fatal("unexpected session")
		}
	}
}
func TestEntryIsSingleUseAndBound(t *testing.T) {
	s := fixture()
	res := s.send(t, s.request(4, start), 303)
	if res.Header.Get("Location") != finish {
		t.Fatal("variable redirect")
	}
	site, c := res.Cookies()[0], res.Cookies()[1]
	if c.Name != entryCookie || c.Domain != "" || c.Path != "/" || !c.Secure || !c.HttpOnly || c.SameSite != http.SameSiteStrictMode || c.MaxAge != 60 {
		t.Fatal("cookie flags")
	}
	next := func(n int) *http.Request { r := s.request(n, finish); r.AddCookie(c); r.AddCookie(site); return r }
	s.send(t, next(2), 401)
	r := next(4)
	r.AddCookie(site)
	s.send(t, r, 401)
	r = next(4)
	r.AddCookie(c)
	s.send(t, r, 403)
	res = s.send(t, next(4), 303)
	s.send(t, next(4), 403)
	if len(res.Cookies()) != 2 || res.Cookies()[1].Name != relayCookie || res.Cookies()[0].MaxAge >= 0 {
		t.Fatal("cookie lifetime")
	}
}
func TestBoundHeaders(t *testing.T) {
	s := fixture()
	for _, n := range []int{1, 2, 3, 4, 5, 6, 8, 9, 13, 14} {
		g := s.groups[host(n)]
		r := s.request(n, "/resolve")
		r.Header.Set("Origin", "https://"+g.Host)
		path := map[int]string{2: "/usage-service/config", 3: "/console/api/v2/operation", 4: "/api/service/status", 13: "/api/state", 14: "/api/accounts"}[n]
		if path == "" {
			path = "/v8/management/config"
		}
		r.Header.Set("X-OAEI-Path", path+"?a=b")
		dev := "parent"
		if n == 4 || n == 13 {
			r.AddCookie(&http.Cookie{Name: relayCookie, Value: s.issue(g, dev, "relay", time.Hour)})
		} else {
			id := s.issue(g, dev, "key", time.Hour)
			r.Header.Set("Authorization", "Bearer "+id)
			r.Header.Set("X-Api-Key", id)
		}
		res := s.send(t, r, 204)
		want := "Bearer " + g.Secret
		if n == 4 {
			want = basic(g)
		}
		if n == 13 {
			want = ""
			if res.Header.Get("X-OAEI-Cookie") != "magpie_web_3430="+g.Secret {
				t.Fatal("missing native cookie")
			}
		}
		if res.Header.Get("X-OAEI-Authorization") != want || (res.Header.Get("X-OAEI-Api-Key") == g.Secret) != (n == 14) {
			t.Fatal("wrong upstream auth")
		}
		r.Header.Set("Origin", navOrigin)
		s.send(t, r, 403)
		r.Header.Del("Origin")
		r.Header.Set("Sec-Fetch-Site", "cross-site")
		s.send(t, r, 403)
		r.Header.Del("Sec-Fetch-Site")
		cookies := r.Header.Get("Cookie")
		r.Header.Del("Cookie")
		s.send(t, r, 401)
		r.Header.Set("Cookie", cookies)
		r.Host = host(n%2 + 1)
		s.send(t, r, 401)
		r.Host = g.Host
		r.Header.Set("X-OAEI-Path", "/v8/management/%2E%2E/inference")
		s.send(t, r, 403)
	}
	g := s.groups[host(1)]
	r := s.request(1, "/resolve")
	r.Header.Set("X-OAEI-Path", "/v8/management/config")
	for _, d := range []time.Duration{-1, time.Hour} {
		r.Header.Set("Authorization", "Bearer "+s.issue(g, "parent", "key", d))
		if d > 0 {
			r.Header.Set("X-OAEI-Path", "/v1/chat/completions")
		}
		s.send(t, r, 403)
	}
}

type fakeTransport func(*http.Request) (*http.Response, error)

func (f fakeTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }
func TestNativeProtocols(t *testing.T) {
	for n := 1; n <= 17; n++ {
		if !known(n) {
			continue
		}
		s := fixture()
		g := s.groups[host(n)]
		s.client.Transport = fakeTransport(func(r *http.Request) (*http.Response, error) {
			if r.Host != g.Host || r.URL.Host != fmt.Sprintf("127.0.0.1:%d", 18500+n) || r.URL.RawQuery != "" {
				t.Fatal("unexpected destination")
			}
			h := http.Header{}
			h.Set("X-OAEI-Group", g.Code)
			body := ""
			switch n {
			case 10, 11, 12, 15, 16, 17:
				var credentials map[string]string
				if r.Method != "POST" || json.NewDecoder(r.Body).Decode(&credentials) != nil || credentials["password"] != g.Secret {
					t.Fatal("missing native authentication")
				}
				if n == 10 || n == 11 || n == 17 {
					h.Set("Set-Cookie", "auth_token=test-session; Domain=it.sc.cn; Path=/api")
				}
				if n == 12 {
					body = `{"data":{"user":{"role":"admin"},"access_token":"session","refresh_token":"refresh","expires_in":3600}}`
				}
				if n == 15 || n == 16 {
					body = `{"success":true,"token":"session"}`
				}
			default:
				if !strings.Contains(r.Header.Get("Accept"), "text/html") {
					t.Fatal("console missing accept")
				}
				body = "<html><head></head><body></body></html>"
				h.Set("Content-Type", "text/html; charset=utf-8")
				if n == 3 {
					h.Set("Content-Security-Policy", "script-src 'nonce-test123' 'strict-dynamic'")
				}
			}
			return &http.Response{StatusCode: 200, Header: h, Body: io.NopCloser(strings.NewReader(body))}, nil
		})
		cookies := s.send(t, s.request(n, start), 303).Cookies()
		r := s.request(n, finish)
		for _, c := range cookies {
			r.AddCookie(c)
		}
		want := 200
		if n == 4 || n == 10 || n == 11 || n == 17 || n == 13 {
			want = 303
		}
		res := s.send(t, r, want)
		if n == 10 || n == 11 || n == 17 {
			landing := map[int]string{10: "/dashboard", 11: "/dashboard", 17: "/home"}
			if res.Header.Get("Location") != landing[n] {
				t.Fatal("wrong landing page")
			}
			cc := res.Cookies()[1]
			if cc.Domain != "" || !cc.HttpOnly || !cc.Secure || cc.Path != "/" {
				t.Fatal("unsafe native cookie")
			}
		}
		if n == 3 {
			b, _ := io.ReadAll(res.Body)
			if !strings.Contains(string(b), `nonce="test123"`) {
				t.Fatal("nonce not preserved")
			}
		}
	}
}
