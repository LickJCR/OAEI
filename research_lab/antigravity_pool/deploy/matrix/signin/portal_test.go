package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"regexp"
	"strings"
	"testing"
	"time"

	"golang.org/x/crypto/bcrypt"
)

func (s *service) web(path string, data url.Values, c *http.Cookie) *http.Request {
	method := "POST"
	if data == nil {
		method = "GET"
	}
	r := httptest.NewRequest(method, navOrigin+path, strings.NewReader(data.Encode()))
	r.Header.Set("X-OAEI-Gate", s.gate)
	r.Header.Set("X-OAEI-Address", "192.0.2.1")
	r.Header.Set("Origin", navOrigin)
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded;charset=UTF-8")
	if c != nil {
		r.AddCookie(c)
	}
	return r
}

func TestAccountAndLogout(t *testing.T) {
	s := fixture()
	hash, err := bcrypt.GenerateFromPassword([]byte("fixture login phrase"), 11)
	if err != nil {
		t.Fatal(err)
	}
	s.sessions = newSessions(map[string]string{"operator": string(hash)})
	form := url.Values{"user": {"operator"}, "password": {"fixture login phrase"}}
	s.send(t, s.web(accountPath, nil, nil), 200)
	s.send(t, s.web("/_oaei/register", form, nil), 401)
	wrong := s.web(accountPath, form, nil)
	wrong.Header.Set("Origin", "https://"+host(3))
	s.send(t, wrong, 403)
	s.send(t, s.web(accountPath, url.Values{"user": {"nobody"}, "password": {"fixture login phrase"}}, nil), 401)
	res := s.send(t, s.web(accountPath, form, nil), 303)
	c := res.Cookies()[0]
	if c.Name != portalCookie || c.Domain != "" || !c.HttpOnly || !c.Secure || c.Path != "/" || c.SameSite != http.SameSiteLaxMode || c.MaxAge != 86400 {
		t.Fatal("portal cookie scope")
	}
	s.send(t, s.web("/_oaei/register", form, c), 404)
	s.send(t, s.web(enterPath, url.Values{"group": {code(7)}}, c), 403)
	group := url.Values{"group": {code(4)}}
	doc := s.send(t, s.web(enterPath, group, c), 200)
	html, _ := io.ReadAll(doc.Body)
	token := regexp.MustCompile(`name=ticket value="(oa1_[A-Za-z0-9_-]+)"`).FindSubmatch(html)
	if len(token) != 2 || strings.Contains(string(html), c.Value) {
		t.Fatal("bad handoff")
	}
	group.Set("ticket", string(token[1]))
	handoff := func() *http.Request { r := s.web(start, group, nil); r.Host = host(4); return r }
	child := s.send(t, handoff(), 303).Cookies()[0]
	s.send(t, handoff(), 403)
	site := s.request(4, "/resolve")
	site.Header.Del("Cookie")
	site.AddCookie(child)
	site.AddCookie(&http.Cookie{Name: "theme", Value: "light"})
	site.Header.Set("X-OAEI-Path", "/api/logs")
	if s.send(t, site, 204).Header.Get("X-OAEI-Cookie") != "theme=light" {
		t.Fatal("internal cookies leaked")
	}
	s.send(t, s.web("/_oaei/logout", url.Values{"action": {"logout"}}, c), 303)
	s.send(t, site, 401)
	s.send(t, s.web("/_oaei/who", nil, c), 401)
}

func TestCopyFieldAndLimits(t *testing.T) {
	s := fixture()
	session := &http.Cookie{Name: portalCookie, Value: "parent"}
	copyField := func(name string) *http.Request {
		r := s.web("/_oaei/copy", url.Values{"field": {name}, "group": {code(4)}}, session)
		r.Header.Set("X-OAEI-Copy", "1")
		return r
	}
	r := copyField("key")
	r.Header.Del("Cookie")
	s.send(t, r, 401)
	r = copyField("key")
	r.Header.Del("X-OAEI-Copy")
	s.send(t, r, 403)
	r = copyField("key")
	r.Header.Set("Origin", "https://"+host(4))
	s.send(t, r, 403)
	s.send(t, copyField("both"), 400)
	for field, want := range map[string]string{"key": s.groups[host(4)].Secret, "account": "operator"} {
		w := httptest.NewRecorder()
		s.ServeHTTP(w, copyField(field))
		if w.Code != 200 || w.Body.String() != want || !strings.Contains(w.Header().Get("Cache-Control"), "no-store") {
			t.Fatal("invalid field response")
		}
	}
	for n := 0; n < 12; n++ {
		if !s.sessions.allow("192.0.2.5") {
			t.Fatal("early throttle")
		}
	}
	if s.sessions.allow("192.0.2.5") || !s.sessions.allow("192.0.2.4") {
		t.Fatal("rate limits")
	}
}

func TestMissingCollectionsAndReleaseFreshness(t *testing.T) {
	path := "/v8/management/config/api-keys/claude"
	cpamp := "/console/api/v2/cpamp/v8/management/config/api-keys"
	for _, tc := range []struct {
		n                  int
		path, config, want string
	}{
		{3, cpamp, `{"config-version":8}`, "{}"},
		{3, cpamp, `{"config-version":8,"api-keys":{}}`, ""},
		{5, path, `{"config-version":8,"api-keys":{"gemini":[]}}`, "[]"},
		{5, path, `{"config-version":8,"api-keys":{"claude":[]}}`, ""},
		{5, path, `{"config-version":8,"api-keys":null}`, ""},
		{5, path, `{"config-version":7}`, ""},
		{5, path + "/unknown", `{"config-version":8}`, ""},
		{1, path, `{"config-version":8}`, ""},
	} {
		if got := missingCollection(tc.n, tc.path, []byte(tc.config)); got != tc.want {
			t.Fatalf("unexpected representation for %s", tc.path)
		}
	}
	for _, tc := range []struct {
		age    time.Duration
		tag    string
		status int
	}{
		{time.Hour, "v1.5.0", 200}, {50 * time.Hour, "v1.5.0", 503}, {0, "bad", 503},
	} {
		w := httptest.NewRecorder()
		serveVersion(w, 14, release{Latest: tc.tag, Current: "1.4.1", Checked: time.Now().Add(-tc.age).Unix()})
		if w.Code != tc.status || tc.status == 200 && !strings.Contains(w.Body.String(), `"has_update":true`) {
			t.Fatal("release cache")
		}
	}
}

func TestCompatKeepsOtherErrors(t *testing.T) {
	s := fixture()
	g := s.groups[host(5)]
	r := s.request(5, "/compat")
	r.Header.Set("X-OAEI-Internal", "compat")
	r.Header.Set("X-OAEI-Path", "/v8/management/config/api-keys/claude")
	r.AddCookie(&http.Cookie{Name: childCookie, Value: s.issue(g, "parent", "site", time.Hour)})
	s.send(t, r, 403)
	r.Header.Set("Authorization", "Bearer "+s.issue(g, "parent", "key", time.Hour))
	for _, status := range []int{401, 404, 502} {
		s.client.Transport = fakeTransport(func(q *http.Request) (*http.Response, error) {
			if q.URL.Path != r.Header.Get("X-OAEI-Path") {
				t.Fatal("unexpected lookup")
			}
			h := http.Header{}
			h.Set("X-OAEI-Group", g.Code)
			return &http.Response{StatusCode: status, Header: h, Body: io.NopCloser(strings.NewReader(`{"error":"other"}`))}, nil
		})
		s.send(t, r, status)
	}
	r.Method = "PATCH"
	s.send(t, r, 404)
}

func TestOmniRevision(t *testing.T) {
	s := fixture()
	if host(17) != "agy-04-02.oaei.it.sc.cn" || code(17) != "AGY-04.02" || !known(17) || known(18) || known(7) {
		t.Fatal("invalid revision reservation")
	}
	original, revised := s.groups[host(10)], s.groups[host(17)]
	id := s.issue(original, "parent", "handoff", time.Minute)
	if s.valid(id, revised, "parent", "handoff", true) || !s.valid(id, original, "parent", "handoff", true) {
		t.Fatal("ticket scope")
	}
	s.sessions.logins["parent"] = loginRecord{"signed-in-user", time.Now().Add(time.Hour)}
	s.pendingHTTPS[17] = true
	s.send(t, s.web(enterPath, url.Values{"group": {code(17)}}, &http.Cookie{Name: portalCookie, Value: "parent"}), 503)
	for field, want := range map[string]string{"account": "signed-in-user", "key": revised.Secret} {
		r := s.web("/_oaei/copy", url.Values{"field": {field}, "group": {code(17)}}, &http.Cookie{Name: portalCookie, Value: "parent"})
		r.Header.Set("X-OAEI-Copy", "1")
		w := httptest.NewRecorder()
		s.ServeHTTP(w, r)
		if w.Code != 200 || w.Body.String() != want || w.Body.String() == original.Secret || !strings.Contains(w.Header().Get("Cache-Control"), "no-store") {
			t.Fatal("wrong credential source")
		}
	}
}
