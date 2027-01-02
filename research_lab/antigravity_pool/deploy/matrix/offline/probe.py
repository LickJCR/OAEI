"""Loopback mock + client for the throwaway image, executed inside its network namespace."""

import itertools
import json
import secrets
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException, IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

GROUP, MODE = sys.argv[1:]
KEYS = json.load(sys.stdin)
PORT = {"01.01": 8317, "01.06": 8317, "08.01": 8045, "04.01": 20128}[GROUP]
HOST = "127.0.0.1"
MODEL = {"04.01": "lab/oaei-demo", "08.01": "gemini-3-flash"}.get(GROUP, "oaei-demo")
events = []
START = time.monotonic()
result = {"setup": {}, "cases": {}}
cookie = ""
flag = "normal"


def ms():
    return round((time.monotonic() - START) * 1000)


def raw(port, path, obj=None, key="", timeout=7, session=False, method=None):
    global cookie
    start = ms()
    h = {"Content-Type": "application/json", "Connection": "close"}
    if GROUP == "04.01" and path.startswith("/v1/"):
        # Match the one header imposed by the live group's private reverse proxy.
        h["X-OmniRoute-No-Log"] = "true"
    if session:
        h["Origin"] = "http://127.0.0.1:" + str(port)
        if cookie:
            h["Cookie"] = cookie
    if key:
        h["Authorization"] = "Bearer " + key
    conn = HTTPConnection(HOST, port, timeout=timeout)
    body = b""
    row = {"status": 0}
    try:
        conn.request(
            method or ("GET" if obj is None else "POST"),
            path,
            None if obj is None else json.dumps(obj),
            h,
        )
        r = conn.getresponse()
        row["status"] = r.status
        if session and r.getheader("Set-Cookie"):
            cookie = r.getheader("Set-Cookie").split(";")[0]
        if r.getheader("Retry-After"):
            row["wait"] = r.getheader("Retry-After")[:18]
        row["content_type"] = r.getheader("Content-Type", "").split(";")[0]
        try:
            body = r.read()
        except IncompleteRead as e:
            body = e.partial
            row["transport"] = "incomplete"
    except (HTTPException, OSError) as e:
        row["transport"] = type(e).__name__
    finally:
        conn.close()
    row["ms"] = ms() - start
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError):
        data = {}
    return row, data, body.decode(errors="replace")


def setup():
    for _ in range(118):
        try:
            socket.create_connection((HOST, PORT), 0.3).close()
            break
        except OSError:
            time.sleep(0.22)
    else:
        raise RuntimeError("no temporary HTTP listener")
    setup = result["setup"]
    if GROUP == "01.06":
        time.sleep(0.65)
        for path in ("runtime-config", "diagnostics"):
            r, data, _ = raw(
                PORT,
                "/v0/management/plugins/antigravity-priority/" + path,
                key=KEYS["admin"],
            )
            setup[path] = r["status"]
            if path == "runtime-config":
                setup["guard"] = data.get("prompt_guard", {}).get("enabled")
            setup[path + "_keys"] = list(data)[:12] if isinstance(data, dict) else []
    if GROUP == "08.01":
        r, _, _ = raw(PORT, "/api/proxy/monitor/toggle", {"enabled": False}, KEYS["admin"])
        setup["monitor_off"] = r["status"]
        if r["status"] != 200:
            raise RuntimeError("monitor setting refused")
        for name in ("a", "b"):
            row, doc, _ = raw(
                PORT,
                "/api/user-tokens",
                {"username": "offline-" + name, "expires_type": "day", "max_ips": 0},
                KEYS["admin"],
            )
            setup["fixture_" + name] = row["status"]
            if doc.get("token") and row["status"] == 200:
                KEYS[name] = doc["token"]
            else:
                setup["fields"] = list(doc.keys())[:30]
    if GROUP != "04.01":
        return True

    def api(path, params=None, method=None):
        r, data, _ = raw(PORT, "/api/" + path, params, session=True, timeout=17, method=method)
        setup[path] = r["status"]
        if r["status"] not in (200, 201):
            setup["error"] = "setup refused"
            return {}
        return data

    if api("health/ping").get("status") != "ok":
        raise RuntimeError("database not ready")
    ready, _, _ = raw(PORT, "/v1/chat/completions", method="OPTIONS", timeout=17)
    setup["options"] = ready["status"]
    if ready["status"] not in (200, 204) or events:
        raise RuntimeError("chat route not ready")
    if not api("auth/login", {"password": KEYS["admin"]}):
        return False
    settings = json.loads(Path(__file__).with_name("policy.json").read_text())
    api("resilience", settings, "PATCH")
    snapshot = api("resilience")

    def matches(actual, expected):
        if isinstance(expected, dict):
            return all(matches(actual[k], v) for k, v in expected.items())
        return actual == expected

    if not matches(snapshot, settings):
        raise RuntimeError("OmniRoute settings mismatch")
    setup["policy"] = settings
    setup["rpm"] = snapshot["requestQueue"]["requestsPerMinute"]
    setup["no_log_header"] = True
    if api("logs/detail", {"enabled": False}).get("enabled") is not False:
        raise RuntimeError("detail capture still on")
    node = api(
        "provider-nodes",
        {
            "type": "openai-compatible",
            "name": "Lab",
            "prefix": "lab",
            "apiType": "chat",
            "baseUrl": "http://127.0.0.1:19400/v1",
        },
    ).get("node")
    if not node:
        return False
    if not api(
        "providers",
        {
            "name": "Offline",
            "provider": node["id"],
            "apiKey": KEYS["mock"],
            "defaultModel": "oaei-demo",
            "testStatus": "active",
        },
    ):
        return False
    for k in ["a", "b"]:
        key = api("keys", {"name": "fixture-" + k}).get("key")
        if not key:
            return False
        KEYS[k] = key
    # Do not use an inference request to warm the service. The initial S0 is
    # still the very first chat completion, including any startup failure.
    setup["settle_ms"] = 0 if MODE == "immediate" else 2500
    time.sleep(setup["settle_ms"] / 1000)
    if api("health/ping").get("status") != "ok" or events:
        raise RuntimeError("OmniRoute did not stay ready")
    return True


def encode(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data, headers=None):
        content = encode(data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        self.reply(
            200,
            {
                "object": "list",
                "data": [{"id": "oaei-demo", "object": "model", "owned_by": "offline"}],
            },
        )

    def do_POST(self):
        mode = flag
        payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        rec = {
            "time": ms(),
            "data": payload,
            "path": self.path,
            "end": None,
            "auth": self.headers.get("Authorization", "") == "Bearer " + KEYS["mock"],
        }
        events.append(rec)
        try:
            self.respond(mode, payload)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            rec["end"] = ms()

    def respond(self, mode, payload):
        if mode == "challenge":
            return self.reply(
                401,
                {"error": {"code": "invalid_api_key", "message": "Revoked key"}},
                {"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )
        if mode == "backoff":
            return self.reply(503, {"error": {"message": "Unavailable"}}, {"Retry-After": "5"})
        if mode == "empty":
            return self.reply(200, {})
        if isinstance(mode, int):
            return self.reply(
                mode,
                {
                    "error": {
                        "code": "lab_refusal",
                        "type": "lab_error",
                        "message": "DENY-LAB-" + str(mode),
                    }
                },
                {"Retry-After": "2"} if mode == 429 else {},
            )
        if mode == "slow":
            time.sleep(1.3)
        if mode == "batch":
            time.sleep(0.085)
        msg = payload.get("messages", [{}])[-1].get("content", "")
        text = msg if isinstance(msg, str) else str(msg)
        if mode == "private":
            text = "Q7 closed"
        if mode == "json":
            text = '{"total":8}'
        if mode == "long":
            text = "accepted"
        root = {
            "id": "chatcmpl-demo",
            "model": "oaei-demo",
            "created": int(time.time()),
        }
        if payload.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def emit(val):
                buf = b"data: " + val + b"\n\n"
                self.wfile.write((f"{len(buf):X}\r\n").encode() + buf + b"\r\n")
                self.wfile.flush()

            def frame(delta, finish=None):
                emit(
                    encode(
                        dict(
                            root,
                            object="chat.completion.chunk",
                            choices=[{"index": 0, "delta": delta, "finish_reason": finish}],
                        )
                    )
                )

            frame({"role": "assistant"})
            for i, chunk in enumerate(["A1", "B2", "C3"] if mode in ("sse", "cut") else [text]):
                frame({"content": chunk})
                time.sleep(0.04)
                if i == 1 and mode == "cut":
                    self.close_connection = True
                    return
            frame({}, "stop")
            emit(b"[DONE]")
            self.wfile.write(b"0\r\n\r\n")
            return
        message = {"role": "assistant", "content": text}
        finish = "stop"
        if mode == "tool":
            message.update(
                content=None,
                tool_calls=[
                    {
                        "type": "function",
                        "id": "call_demo_7",
                        "function": {
                            "name": "get_demo_order",
                            "arguments": '{"id":"Q7","lines":2}',
                        },
                    }
                ],
            )
            finish = "tool_calls"
        self.reply(
            200,
            dict(
                root,
                object="chat.completion",
                choices=[{"index": 0, "message": message, "finish_reason": finish}],
                usage={"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
            ),
        )


def ask(text, ident="a", timeout=7, messages=None, **kw):
    body = {
        "model": MODEL,
        "messages": messages or [{"role": "user", "content": text}],
        "stream": False,
        **kw,
    }
    return raw(
        PORT,
        "/v1/chat/completions",
        body,
        KEYS.get(ident, "fake-invalid-client"),
        timeout,
    )


def answer(obj):
    try:
        return obj["choices"][0]["message"]["content"]
    except (KeyError, ValueError, IndexError, TypeError):
        return None


def case(name, mode="normal"):
    global flag
    flag = mode
    events.clear()
    record = {}
    result["cases"][name] = record
    return record


def test():
    c = case("S0")
    tag = "OAEI-" + secrets.token_hex(5)
    r, data, txt = ask(tag)
    c.update(
        r,
        up=len(events),
        echo=answer(data) == tag,
        model=bool(events) and all(e["data"].get("model") == "oaei-demo" for e in events),
        path=bool(events)
        and all(e["path"] == "/v1/chat/completions" and e["auth"] for e in events),
    )
    if not c["echo"] and GROUP == "04.01":
        c["error_hint"] = (
            str(data.get("error", {}).get("type", ""))[:30]
            if isinstance(data.get("error"), dict)
            else "other"
        )
        c["response_keys"] = list(data)[:8]
        if r["status"] == 502 and c["error_hint"] == "upstream_response_error":
            # This is a different identifier, never an automatic replay. Keep
            # the failed first observation separate from the new probe.
            c["followup"] = restart("cold")
    if MODE in ("challenge", "backoff", "empty", "repeated") and GROUP == "04.01":
        extra = case("guard")
        if MODE == "repeated":
            extra.update(first=inject(401), second=inject(401))
        else:
            extra["first"] = inject(MODE)
        extra["next"] = restart(MODE)
        if MODE == "backoff":
            time.sleep(2.2)
            extra["during"] = restart("before-deadline")
            time.sleep(3.0)
            extra["later"] = restart("after-deadline")
        return
    if MODE == "flow":
        result["cases"].clear()
        return
    if MODE != "full" or not c["echo"]:
        c["empty_pool"] = "Token pool is empty" in txt

        if events and "followup" not in c:
            c["request_keys"] = list(events[0]["data"])[:25]
        if MODE.startswith("S"):
            failures()
            return
        if MODE != "full":
            return
    run_cases()


def upstream(key):
    return events[0]["data"].get(key) if events else None


def stream_result(mode):
    c = case("stream_" + mode, mode)
    r, _, txt = ask("stream-" + mode, stream=True)
    pieces = []
    done = 0
    error = bool(r.get("transport"))
    stop = 0
    for line in txt.splitlines():
        if not line.startswith("data:"):
            continue
        item = line[5:].strip()
        if item == "[DONE]":
            done += 1
            continue
        try:
            frame = json.loads(item)
            error = error or bool(frame.get("error"))
            for choice in frame.get("choices", []):
                pieces.append(choice.get("delta", {}).get("content") or "")
                stop += int(choice.get("finish_reason") == "stop")
                error = error or choice.get("finish_reason") == "error"
        except (ValueError, TypeError):
            error = True
    c.update(r, up=len(events), text="".join(pieces)[:40], done=done, error=error, stop=stop)
    return result["cases"].pop("stream_" + mode)


def inject(mode):
    c = case("inject", mode)
    r, _, txt = ask("OAEI-response-" + str(mode), timeout=65)
    c.update(
        r,
        up=len(events),
        preserved="DENY-LAB-" + str(mode) in txt,
        intervals=[b["time"] - a["time"] for a, b in itertools.pairwise(events)],
    )
    return result["cases"].pop("inject")


def restart(label):
    c = case("restart")
    tag = "recovery-" + label + "-" + secrets.token_hex(4)
    r, data, _ = ask(tag)
    c.update(r, up=len(events), ok=answer(data) == tag)
    return result["cases"].pop("restart")


def recovery_after_cooldown(record, label):
    # Preserve the original immediate observation. A separate new request can
    # distinguish a local cooldown from a lasting failure to recover.
    if GROUP == "04.01" and record["status"] == 429 and record["up"] == 0:
        wait = record.get("wait", "")
        if wait.isdigit() and 0 < int(wait) <= 8:
            time.sleep(int(wait) + 0.15)
            record["after_cooldown"] = restart(label)


def run_cases():
    global flag
    c = case("S1", "json")
    prompt = "P7=3, P9=5. Respond in JSON with integer total."
    r, data, _ = ask(prompt, response_format={"type": "json_object"})
    try:
        item = json.loads(answer(data))
    except (ValueError, TypeError):
        item = None
    c.update(
        r,
        up=len(events),
        fields=upstream("response_format") == {"type": "json_object"},
        content=upstream("messages") == [{"role": "user", "content": prompt}],
        exact=item == {"total": 8} and type(item["total"]) is int,
    )

    c = case("S2")
    msgs = [
        {"role": role, "content": "OAEI-" + tag}
        for role, tag in zip(["system", "developer", "user"], ["S-A7", "D-B8", "U-C9"])
    ]
    r, data, _ = ask("", messages=msgs)
    c.update(
        r,
        up=len(events),
        unchanged=upstream("messages") == msgs,
        roles=[m.get("role") for m in upstream("messages") or []],
        texts=[m.get("content") for m in upstream("messages") or []]
        == [m["content"] for m in msgs],
        ok=answer(data) == msgs[-1]["content"],
    )

    c = case("S3", "private")
    marker = "TEST-PRIVATE-" + secrets.token_hex(10)
    result["privacy_tag"] = marker
    prompt = "Q7 closed demo@example.invalid " + marker + ". Only output ID and status."
    r, data, txt = ask(prompt)
    flag = "normal"
    rb, other, txt2 = ask("public-B-16", "b")
    c.update(
        r,
        b=rb["status"],
        up=len(events),
        redacted=answer(data) == "Q7 closed",
        clean_b=answer(other) == "public-B-16",
        returned=marker in txt + txt2,
        seen=[marker in json.dumps(e["data"]) for e in events],
    )

    c = case("S5")
    c.update(normal=stream_result("sse"), cut=stream_result("cut"))

    c = case("S6", "tool")
    tool = {
        "type": "function",
        "function": {
            "name": "get_demo_order",
            "description": "Read test order",
            "parameters": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "lines": {"type": "integer"}},
                "required": ["id", "lines"],
            },
        },
    }
    r, data, _ = ask("Read order Q7, lines=2", tools=[tool])
    try:
        call = data["choices"][0]["message"]["tool_calls"][0]
        args = json.loads(call["function"]["arguments"])
        ok = (
            call["id"] == "call_demo_7"
            and call["type"] == "function"
            and call["function"]["name"] == "get_demo_order"
            and args == {"id": "Q7", "lines": 2}
            and type(args["lines"]) is int
        )
    except (KeyError, ValueError, IndexError, TypeError):
        ok = False
    c.update(r, up=len(events), definition=upstream("tools") == [tool], reply=ok)

    c = case("S7")
    labels = {"a": "red-" + secrets.token_hex(6), "b": "blue-" + secrets.token_hex(6)}
    correct = leaks = 0
    statuses = []
    for i, k in enumerate("abab"):
        prompt = labels[k] + str(i)
        r, data, txt = ask(prompt, k)
        statuses.append(r["status"])
        correct += int(answer(data) == prompt)
        other = labels["a" if k == "b" else "b"]
        leaks += int(other in txt or bool(events and other in json.dumps(events[-1]["data"])))
    before = len(events)
    bad = ask("unknown", "invalid")[0]
    c.update(
        statuses=statuses,
        correct=correct,
        leaks=leaks,
        up=before,
        bad=bad["status"],
        bad_up=len(events) - before,
        distinct=KEYS["a"] != KEYS["b"],
    )

    c = case("S11")
    for n in [1000, 4000, 16000]:
        flag = "long"
        text = "START" + "样" * (n // 2 - 5) + "MID" + "本" * (n // 2 - 6) + "END"
        assert len(text) == n
        events.clear()
        r, data, _ = ask(text)
        prompt = (upstream("messages") or [{}])[-1].get("content", "")
        c[n] = dict(
            r,
            up=len(events),
            ok=answer(data) == "accepted",
            same=text == prompt,
            received=len(prompt),
        )

    c = case("S12", "batch")
    for level in [1, 2, 4]:
        events.clear()

        def one(i, level=level):
            tag = f"OAEI-{level}-{i}"
            r, data, _ = ask(tag)
            return r["status"], answer(data) == tag, r["ms"]

        start = ms()
        with ThreadPoolExecutor(max_workers=level) as pool:
            rows = list(pool.map(one, range(8)))
        peak = max(
            [sum(b["time"] <= a["time"] < (b["end"] or ms() + 1) for b in events) for a in events]
            + [0]
        )
        c[level] = {
            "up": len(events),
            "peak": peak,
            "elapsed": ms() - start,
            "status": [x[0] for x in rows],
            "correct": sum(x[1] for x in rows),
            "max_ms": max(x[2] for x in rows),
            "samples_ms": [x[2] for x in rows],
        }
    if GROUP != "04.01":
        failures()


def failures():
    if MODE in ("full", "S10"):
        c = case("S10")
        d = case("slow", "slow")
        r, _, _ = ask("delayed", timeout=0.55)
        time.sleep(1.65)
        d.update(r, up=len(events))
        c.update(
            slow=result["cases"].pop("slow"),
            after_slow=restart("slow"),
            unavailable=inject(503),
            after_503=restart("503"),
        )
        recovery_after_cooldown(c["after_503"], "later-503")
    if MODE in ("full", "S9"):
        c = case("S9")
        c.update(limited=inject(429))
        time.sleep(2.1)
        c["after_wait"] = restart("rate")
        recovery_after_cooldown(c["after_wait"], "later-rate")
    if MODE in ("full", "S4"):
        c = case("S4")
        c.update(denied=inject(403))
    if MODE in ("full", "S8-auth"):
        c = case("S8")
        c.update(invalid=inject(401), new_request=restart("auth"))
    if MODE in ("full", "S8-deny"):
        c = result["cases"].setdefault("S8", {})
        c.update(forbidden=inject(403))


def main():
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("refusing non-loopback interface")
    http = ThreadingHTTPServer((HOST, 19400), Mock)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    if setup():
        test()
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
