package main

import (
	"crypto/subtle"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"regexp"
	"strings"
	"time"
)

type release struct {
	Latest  string
	Current string
	Checked int64
	Bundle  string
	Assets  []string
}

var semver = regexp.MustCompile("^v?[0-9]{1,4}[.][0-9]{1,4}[.][0-9]{1,5}$")
var bundleFile = regexp.MustCompile("^/console/assets/[A-Za-z0-9_-]+[.](js|css)$")
var familyPath = regexp.MustCompile("^/v8/management/config/api-keys/(gemini|interactions|codex|xai|claude|meta|vertex|openai-compatibility)$")

func metadata(n int) release {
	b, err := os.ReadFile("versions.json")
	var set map[int]release
	if err != nil || len(b) > 32768 || json.Unmarshal(b, &set) != nil {
		return release{}
	}
	return set[n]
}
func newer(latest, current string) bool {
	var a, b [3]int
	fmt.Sscanf(strings.TrimPrefix(latest, "v"), "%d.%d.%d", &a[0], &a[1], &a[2])
	fmt.Sscanf(strings.TrimPrefix(current, "v"), "%d.%d.%d", &b[0], &b[1], &b[2])
	for i := range a {
		if a[i] != b[i] {
			return a[i] > b[i]
		}
	}
	return false
}
func serveVersion(w http.ResponseWriter, n int, d release) {
	age := time.Now().Unix() - d.Checked
	if age < 0 || age > 48*3600 || !semver.MatchString(d.Latest) || (n == 14 && !semver.MatchString(d.Current)) {
		http.Error(w, "release_metadata_unavailable", 503)
		return
	}
	w.Header().Set("X-OAEI-Release-Checked", time.Unix(d.Checked, 0).UTC().Format(time.RFC3339))
	w.Header().Set("Content-Type", "application/json")
	if n == 14 {
		json.NewEncoder(w).Encode(map[string]any{"latest_version": strings.TrimPrefix(d.Latest, "v"), "current_version": d.Current,
			"has_update": newer(d.Latest, d.Current), "download_url": "https://github.com/lbjlaq/Antigravity-Manager/releases/tag/" + d.Latest,
			"source": "GitHub API (OAEI cache)", "channel": "stable"})
		return
	}
	json.NewEncoder(w).Encode(map[string]string{"latest-version": d.Latest})
}

// Only the documented, optional v8 provider collections have an empty
// representation. Unknown paths, errors and non-empty providers are preserved.
func missingCollection(n int, path string, config []byte) string {
	var cfg map[string]json.RawMessage
	if json.Unmarshal(config, &cfg) != nil || string(cfg["config-version"]) != "8" {
		return ""
	}
	raw, has := cfg["api-keys"]
	if n == 3 && path == "/console/api/v2/cpamp/v8/management/config/api-keys" {
		if !has {
			return "{}"
		}
		return ""
	}
	if n != 5 || !familyPath.MatchString(path) {
		return ""
	}
	if has {
		var keys map[string]json.RawMessage
		if json.Unmarshal(raw, &keys) != nil || keys == nil {
			return ""
		}
		if _, found := keys[strings.TrimPrefix(path, "/v8/management/config/api-keys/")]; found {
			return ""
		}
	}
	return "[]"
}
func (s *service) compat(w http.ResponseWriter, r *http.Request, g group, session string) {
	path := r.Header.Get("X-OAEI-Path")
	origin := r.Header.Get("Origin")
	if (origin != "" && origin != "https://"+g.Host) || r.Header.Get("Sec-Fetch-Site") == "cross-site" {
		denied(w, 403)
		return
	}
	token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if !ok || (!s.valid(token, g, session, "key", false) && subtle.ConstantTimeCompare([]byte(g.Secret), []byte(token)) != 1) {
		denied(w, 403)
		return
	}
	prefix := "/v8/management/"
	if g.N == 3 {
		prefix = "/console/api/v2/cpamp" + prefix
	}
	config := prefix + "config"
	version := (g.N == 3 || g.N == 5) && r.Method == "GET" && path == prefix+"server/latest-version"
	if g.N == 14 && path == "/api/system/updates/check" && r.Method == "POST" {
		body, err := io.ReadAll(io.LimitReader(r.Body, 1025))
		var options struct{ Channel string }
		if err != nil || len(body) > 1024 || (len(body) > 0 && json.Unmarshal(body, &options) != nil) {
			denied(w, 400)
			return
		}
		if options.Channel != "" && options.Channel != "stable" {
			http.Error(w, "only_stable_releases_cached", 503)
			return
		}
		version = true
		config = "/api/accounts"
	}
	readOnly := r.Method == "GET" && ((g.N == 3 && path == prefix+"config/api-keys") || (g.N == 5 && familyPath.MatchString(path)))
	if !readOnly && !version {
		denied(w, 404)
		return
	}
	fetch := func(path string) (int, []byte) {
		res, err := s.upstream(r.Context(), g, path, nil, "Bearer "+g.Secret)
		if err != nil {
			return 503, nil
		}
		defer res.Body.Close()
		const max = 4 << 20
		content, err := io.ReadAll(io.LimitReader(res.Body, max+1))
		if err != nil || len(content) > max {
			return 503, nil
		}
		return res.StatusCode, content
	}
	if version {
		// The application still authenticates this group, but only the host
		// fetches public release metadata, never an isolated application.
		status, _ := fetch(config)
		if status != 200 {
			w.WriteHeader(status)
			return
		}
		serveVersion(w, g.N, metadata(g.N))
		return
	}
	status, b := fetch(path)
	if status == 404 {
		var e struct{ Error string }
		if json.Unmarshal(b, &e) == nil && e.Error == "not_found" {
			code, data := fetch(config)
			if code == 200 {
				if value := missingCollection(g.N, path, data); value != "" {
					w.Header().Set("X-OAEI-Collection", "unconfigured")
					status, b = 200, []byte(value)
				}
			}
		}
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	w.Write(b)
}
