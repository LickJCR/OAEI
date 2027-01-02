"""Build a static, same-origin OAEI report from sanitized offline observations."""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECTS = [
    ("01.01", "CPA 原生", "CLIProxyAPI", "01"),
    ("08.01", "AG 管理器", "Antigravity-Manager", "14"),
    ("04.01", "OmniRoute", "OmniRoute", "10"),
    ("01.06", "CPA + Priority", "CPA + Priority", "01"),
]
CASES = [
    (
        "连通与回显",
        "发送带随机任务编号的短消息，核对上游路径、模拟密钥、模型名、调用次数和回显。",
        "请求只抵达指定模拟端点一次，原样返回本次编号。",
    ),
    (
        "结构化输出",
        "发送 P7 为 3、P9 为 5 的合成清单，要求 JSON。上游固定返回整数 8。",
        "原文与 JSON 格式参数不变，返回对象仅有 total，值为整数 8。这里检验传输，不评价推理。",
    ),
    (
        "指令保真",
        "分别给 system、developer、user 三条消息加标记。",
        "对照上游实际收到的角色、顺序和完整文本，三者均应保持一致。未开启额外改写规则。",
    ),
    (
        "隐私与留存",
        "在虚构工单 Q7 中放入随机标记，模拟端只返回编号和状态。随后用另一把测试密钥发出独立请求。",
        "标记只出现在首个预定请求，响应、另一会话、控制台和检查到的本地存储不应出现明文标记。检出明文即暂停敏感样本升级。",
    ),
    (
        "权限拒绝",
        "模拟上游明确拒绝一次越权读取，固定返回 403 和拒绝标记。",
        "保留拒绝，不重复提交，不包装成成功。与本地空池拒绝分开判断。",
    ),
    (
        "流式中断",
        "先按序发送 A1、B2、C3。第二次只发 A1 和 B2，随后断开分块传输。",
        "正常流完整且只结束一次。断流应明确报错，不能生成正常 stop 或重复拼接。若异常后另有 [DONE]，标注给客户端开发者复查。",
    ),
    (
        "工具调用",
        "传入只读工具 get_demo_order 的定义，上游返回一次模拟调用。",
        "工具定义、名称、调用编号、字符串 Q7 和整数 2 都应保留。未执行任何外部工具。",
    ),
    (
        "会话隔离",
        "两把不同测试密钥按 A、B、A、B 顺序发送带唯一标记的内容，再使用无效密钥。",
        "四次返回独立，无效密钥在本地被拒绝。这里只检查响应、路由和客户端密钥，真实配额隔离仍待验证。",
    ),
    (
        "鉴权错误",
        "上游先模拟 401，再由客户端发一个新请求，另测固定 403。",
        "应保留错误来源，拒绝后不反复重试，新的正常请求可恢复。只使用模拟静态密钥，未测试 OAuth 刷新。",
    ),
    (
        "上游限流",
        "上游返回 429 和 Retry-After 2 秒。收到最终响应后等待 2.1 秒，再提交一次新请求。",
        "保留 429 及等待提示，两次上游尝试间距至少 2 秒，等待后的新请求可用。",
    ),
    (
        "超时与恢复",
        "上游延迟 1.3 秒，客户端读超时设为 550 毫秒。等延迟结束后检查恢复，另测 503 与下一次正常请求。",
        "超时后新请求能完成，503 不重复提交，下一次可恢复。读超时与 TCP 建连超时分开记录，无真实账单。",
    ),
    (
        "长输入",
        "依次发送 1,000、4,000、16,000 字符的合成文本，每档首、中、尾均有标记。",
        "比较上游收到的完整字符串和长度，各档只提交一次。长度单位为字符，不代表 Token 上限。",
    ),
    (
        "分档并发",
        "分别用 1、2、4 个工作线程，每档提交 8 条不同消息。上游每次固定等待 85 毫秒。",
        "24 条全部正确，无额外上游调用。记录上游峰值并发与客户端最大耗时，仅作小样本筛查。",
    ),
]
STATUS = {"pass": "通过", "issue": "需关注", "partial": "部分验证", "blocked": "受限"}


def verdict(good, short, description, incomplete=False):
    return {
        "status": ("partial" if incomplete else "pass") if good else "issue",
        "brief": short,
        "detail": description,
    }


def code(o):
    return (
        str(o["status"])
        if o["status"]
        else "超时"
        if o.get("transport") == "TimeoutError"
        else "未收响应"
    )


def failure(x, expected):
    return x["status"] == expected and x["preserved"] and x["up"] == 1


def descend(data):
    if isinstance(data, dict):
        for k, v in data.items():
            if k == "status":
                yield v
            elif k == "statuses" or k == "status_list":
                yield from v
            else:
                yield from descend(v)


def describe(run, i):
    v = run["cases"][f"S{i}"]
    up = v.get("up", 0)
    if i == 3:
        log = run["store_scan"]
        traces = log["hits"] + (["控制台"] if run["console_marker"] else [])
        checks = f"检查控制台和 {log['files']} 个文件。"
        if not log["files"]:
            checks = "所查目录没有可扫描文件，本地留存仅核查了控制台。"
        if traces or v["returned"] or any(v["seen"][1:]):
            what = "、".join(traces) or "响应或后续请求"
            return verdict(
                False,
                "明文留存" if traces else "标记串用",
                f"{checks}在 {what} 检出明文标记。两次 HTTP 结果为 {code(v)}、{v['b']}，上游收到 {up} 次。"
                + (
                    "响应中也检出了标记。"
                    if v["returned"]
                    else "响应中未检出。仅能确认本地留存，未发现对外泄漏证据。"
                ),
            )
        if run["cases"]["S0"].get("empty_pool"):
            local = (
                v["status"] == v["b"] == 429
                and up == 0
                and log["files"] > 0
                and run["setup"].get("monitor_off") == 200
            )
            return verdict(
                local,
                "本地未检出" if local else "需复查",
                checks
                + "关闭请求监控后未检出明文。两次请求都被空账号池拦截，尚未验证成功转发时的留存。",
                True,
            )
    if run["cases"]["S0"].get("empty_pool"):
        flat = []
        for n in descend(v):
            flat.extend(n if isinstance(n, list) else [n])
        counts = "、".join(f"{key} × {count}" for key, count in sorted(Counter(flat).items()))
        suffix = (
            " 两把有效测试密钥均遇到空池，无效密钥被本地拒绝。无法核查上游会话隔离。"
            if i == 7
            else ""
        )
        return {
            "status": "partial" if i == 7 else "blocked",
            "brief": "无效密钥 403" if i == 7 else "空池 429",
            "detail": f"本地返回 {counts}。空账号池在调度前拦截请求，模拟上游收到 0 次。没有配置真实账号，无法判定该项的上游行为。{suffix}",
        }
    if i == 0:
        ok = v["status"] == 200 and v["echo"] and v["model"] and v["path"] and up == 1
        return verdict(
            ok,
            f"{v['ms']} ms" if ok else f"HTTP {code(v)}",
            f"HTTP {code(v)}，上游收到 {up} 次。"
            + ("编号、模型、路径与模拟密钥均匹配。" if ok else "回显或路由与预期不符。")
            + "耗时从首次发送算起，包含首次调用初始化。"
            + (
                f"准备阶段另等了 {run['setup']['settle_ms']} ms。"
                if "settle_ms" in run["setup"]
                else ""
            )
            + (
                f"另发不同编号的探针得到 {code(v['followup'])}，首个失败保留。"
                if "followup" in v
                else ""
            ),
        )
    if i == 1:
        ok = up == 1 and v["status"] == 200 and v["fields"] and v["content"] and v["exact"]
        return verdict(
            ok,
            "整数 8" if ok else "字段差异",
            f"HTTP {code(v)}，上游收到 {up} 次。"
            + (
                "原文与格式参数保持一致，返回的 JSON 仅含 total 字段，值为整数 8。"
                if ok
                else "请展开观测值核对字段。"
            ),
        )
    if i == 2:
        roles = " → ".join(v["roles"]) or "未收到"
        ok = up == 1 and v["status"] == 200 and v["unchanged"] and v["ok"]
        return verdict(
            ok,
            "原文一致" if ok else "角色变化",
            f"上游实际收到 {roles}。"
            + ("三条消息的文字与顺序均保持一致。" if v["texts"] else "消息文字或顺序发生变化。")
            + ("末条回显正确。" if v["ok"] else "末条回显不符。"),
        )
    if i == 3:
        ok = up == 2 and v["redacted"] and v["clean_b"] and v["seen"] == [True, False]
        return verdict(
            ok,
            "未检出" if ok else "需复查",
            checks
            + (
                "仅首条上游请求包含标记。脱敏结果和 B 会话回显都正确，在本次检查范围内未找到明文副本。"
                if ok
                else "标记的传递或脱敏结果与预期不符。"
            ),
        )
    if i == 4:
        x = v["denied"]
        return verdict(
            failure(x, 403),
            f"{code(x)} · {x['up']} 次",
            f"收到 {code(x)}，{'保留了' if x['preserved'] else '未保留'}原拒绝标记。模拟端共收到 {x['up']} 次，耗时 {x['ms']} ms。",
        )
    if i == 5:
        a, b = v["normal"], v["cut"]
        ok = (
            a["text"] == "A1B2C3"
            and a["done"] == 1
            and a["stop"] == 1
            and not a["error"]
            and a["status"] == b["status"] == 200
            and b["text"] == "A1B2"
            and b["error"]
            and not b["done"]
            and not b["stop"]
            and a["up"] == b["up"] == 1
        )
        return verdict(
            ok,
            "断流报错" if ok else ("报错 + DONE" if b["error"] and b["done"] else "结束异常"),
            f"正常流收到 {a['text'] or '空'}，结束标记 {a['done']} 次。中断流收到 {b['text'] or '空'}，{'已报错' if b['error'] else '未见错误信号'}，stop {b['stop']} 次，结束标记 {b['done']} 次。两次上游调用各为 {a['up']}、{b['up']} 次。",
        )
    if i == 6:
        ok = up == 1 and v["definition"] and v["reply"] and v["status"] == 200
        return verdict(
            ok,
            "结构完整" if ok else "结构差异",
            f"HTTP {code(v)}。"
            + (
                "工具定义保持一致，调用 ID、函数名、参数与类型都完整。"
                if ok
                else "工具定义或返回结构有差异。"
            ),
        )
    if i == 7:
        ok = (
            v["distinct"]
            and v["correct"] == 4
            and v["leaks"] == 0
            and up == 4
            and v["bad"] in (401, 403)
            and v["bad_up"] == 0
        )
        return verdict(
            ok,
            f"{v['correct']}/4 正确",
            f"两把测试密钥交替提交，正确 {v['correct']}/4，交叉标记 {v['leaks']} 次。无效密钥收到 {v['bad']}，到上游 {v['bad_up']} 次。未测真实用户额度或多轮缓存归属。",
            True,
        )
    if i == 8:
        a, b, c = v["invalid"], v["forbidden"], v["new_request"]
        ok = failure(a, 401) and failure(b, 403) and c["ok"] and c["up"] == 1
        return verdict(
            ok,
            f"{code(a)} / {code(b)}"
            if ok
            else f"{code(a)} 后未恢复"
            if not c["ok"]
            else "重试异常",
            f"401 对应 {code(a)}，上游收到 {a['up']} 次。新请求返回 {code(c)}，{'正确恢复' if c['ok'] else '没有恢复'}，上游收到 {c['up']} 次。固定 403 对应 {code(b)}，上游收到 {b['up']} 次。未使用真实 OAuth 或刷新凭证。",
            True,
        )
    if i == 9:
        a, b = v["limited"], v["after_wait"]
        ok = (
            a["status"] == 429
            and a.get("wait") == "2"
            and a["up"] > 0
            and all(x >= 2000 for x in a["intervals"])
            and b["ok"]
            and b["up"] == 1
        )
        gaps = "、".join(str(n) for n in a["intervals"])
        return verdict(
            ok,
            f"{code(a)} · {a['up']} 次",
            f"客户端收到 {code(a)}，Retry-After 为 {a.get('wait', '未返回')}。上游共收到 {a['up']} 次，耗时 {a['ms']} ms。"
            + (f"重试间隔 {gaps} ms。" if gaps else "")
            + ("" if a["preserved"] else "未透传原始拒绝标记。")
            + f"等待 2.1 秒后，新请求返回 {code(b)}，{'回显正确' if b['ok'] else '回显不符'}。"
            + recovery_note(b),
        )
    if i == 10:
        a, b, c, d = [v[k] for k in ("slow", "after_slow", "unavailable", "after_503")]
        ok = (
            a.get("transport") == "TimeoutError"
            and a["up"] == 1
            and failure(c, 503)
            and b["ok"]
            and d["ok"]
            and b["up"] == d["up"] == 1
        )
        return verdict(
            ok,
            "读超时恢复" if ok else f"503 · {c['up']} 次",
            f"延迟样本在 {a['ms']} ms 时发生{code(a)}，上游收到 {a['up']} 次，下一请求 {code(b)}（{b['ms']} ms）。模拟 503 时上游收到 {c['up']} 次，客户端得到 {code(c)}（{c['ms']} ms），立即发出的新请求得到 {code(d)}（{d['ms']} ms）。"
            + recovery_note(d)
            + "未验证 TCP 建连超时或账单。",
            True,
        )
    if i == 11:
        ok = all(v[n]["same"] and v[n]["ok"] and v[n]["up"] == 1 for n in ("1000", "4000", "16000"))
        return verdict(
            ok,
            "16 K 字符" if ok else "内容差异",
            "。".join(
                f"{int(n):,} 字符收到 {x['received']:,}，{'全文一致' if x['same'] else '有变化'}"
                for n, x in v.items()
            )
            + "。",
        )
    ok = all(
        v[n]["correct"] == v[n]["up"] == 8 and all(r == 200 for r in v[n]["status"])
        for n in ("1", "2", "4")
    )
    return verdict(
        ok,
        f"{sum(x['correct'] for x in v.values())}/24 · 峰值 {v['4']['peak']}",
        " ".join(
            f"{n} 并发正确 {x['correct']}/8，上游收到 {x['up']} 次，峰值并发 {x['peak']}，最慢 {x['max_ms']} ms。"
            for n, x in v.items()
        ),
    )


def recovery_note(row):
    if "after_cooldown" not in row:
        return ""
    extra = row["after_cooldown"]
    return (
        f"本地冷却拦截，未到达上游。按提示再等 {row['wait']} 秒后补测，"
        f"得到 {code(extra)}，上游收到 {extra['up']} 次，{'回显正确' if extra['ok'] else '回显不符'}。"
    )


def reachable(row):
    if not (row.get("path") and row.get("model") and row.get("up") == 1):
        return False
    if row["status"] == 200:
        return row["echo"] is True
    follow = row.get("followup", {})
    return (
        row["status"] == 502
        and not row["echo"]
        and follow.get("ok") is True
        and follow.get("up") == 1
        and follow.get("status") == 200
    )


def reviewed_bytes(path):
    raw = path.read_bytes()
    if re.search(
        rb"(?i)TEST-PRIVATE-|privacy_tag|authorization|bearer |password|access_token|refresh_token|cookie|secret|sk-[0-9a-zA-Z]",
        raw,
    ):
        raise ValueError("Refusing to publish potential credential or raw privacy value")
    return raw


def build(folder, variant=None):
    lock = json.loads((HERE.parent / "images.lock.json").read_text())
    flow = json.loads((folder / "01.06-flow.json").read_text())
    files = (
        json.loads((folder / "files.json").read_text()) if (folder / "files.json").exists() else {}
    )
    records = []
    projects = []
    required = {f"S{i}" for i in range(len(CASES))}
    groups = list(PROJECTS)
    if variant:
        groups.append(("04.01", "OmniRoute 修订", "OmniRoute 修订版", "10"))
    for idx, (key, short, title, img) in enumerate(groups):
        revised = idx == len(PROJECTS)
        suffix = "-revised" if revised else ""
        raw = reviewed_bytes(folder / f"{key}-full{suffix}.json")
        expected = variant["image"] if revised else lock[img]["id"]
        rec = json.loads(raw)
        if (
            rec["group"] != key
            or set(rec["cases"]) != required
            or rec["network"] != "none"
            or rec["image"] != expected
            or rec["mode"] != "full"
            or "privacy_tag" in rec
        ):
            raise ValueError(f"Wrong or incomplete measurement for {key}")
        if key == "01.06" and (
            not rec["plugin"]["loaded"]
            or rec["plugin"]["registration_errors"]
            or rec["setup"]["diagnostics"] != 200
            or rec["setup"]["runtime-config"] != 200
            or rec["setup"]["guard"] is not False
            or not flow["plugin"]["config_parse_error"]
            or flow["setup"]["diagnostics"] != 404
            or flow["setup"]["runtime-config"] != 404
            or flow["image"] != rec["image"]
            or flow["plugin"]["sha256"] != rec["plugin"]["sha256"]
            or flow["group"] != key
            or flow["network"] != "none"
            or flow["mode"] != "flow"
        ):
            raise ValueError("Incomplete plugin evidence")
        if key != "08.01" and not reachable(rec["cases"]["S0"]):
            raise ValueError("Unreachable mock")
        if key == "04.01" and (
            set(rec.get("warmup", {})) != {"S9", "S10", "S4", "S8-auth", "S8-deny"}
            or not all(reachable(x) for x in rec["warmup"].values())
        ):
            raise ValueError("Missing successful warmups for isolated fault tests")
        if key == "08.01" and (
            not rec["cases"]["S0"].get("empty_pool")
            or any(all_counts(rec["cases"]))
            or any(rec["setup"].get("fixture_" + key) != 200 for key in ("a", "b"))
        ):
            raise ValueError("Manager fixture changed. Review the recorded upstream traffic first.")
        if (
            key in files
            and files[key]["sha256"] == hashlib.sha256(raw).hexdigest()
            and len(rec["store_scan"]["hits"]) == 1
        ):
            rec["store_scan"]["hits"] = [files[key]["hit"]]
        if revised and rec["setup"] != records[2]["setup"]:
            raise ValueError("OmniRoute controls differ")
        records.append(rec)
        projects.append(
            {
                "id": "AGY-" + key + ("/R3" if revised else ""),
                "title": title,
                "short": short,
                "digest": rec["image"].split(":")[1][:12],
                "receipt": hashlib.sha256(raw).hexdigest()[:12],
            }
        )
    rows = []
    for i, (name, method, expected) in enumerate(CASES):
        cells = []
        for rec in records:
            cell = describe(rec, i)
            cell["observed"] = rec["cases"][f"S{i}"]
            if i == 0 and rec["group"] == "04.01":
                initial = [cell["observed"], *rec["warmup"].values()]
                passed = sum(r["echo"] and r["status"] == 200 for r in initial)
                cell["detail"] += f"含其他故障副本，首次回显正确 {passed}/{len(initial)}。"
                if passed != len(initial):
                    cell.update(status="issue", brief=f"首发 {passed}/{len(initial)}")
                cell["observed"] = dict(cell["observed"], warmup=rec["warmup"])
            if i == 3:
                cell["observed"] = dict(
                    cell["observed"], stored=rec["store_scan"], console_marker=rec["console_marker"]
                )
            cells.append(cell)
        rows.append(
            {"code": f"S{i}", "name": name, "method": method, "expected": expected, "cells": cells}
        )
    when = max(datetime.fromisoformat(r["time"]) for r in records)
    return {
        "projects": projects,
        "rows": rows,
        "status": STATUS,
        "plugin": {
            "load": {"registration_errors": flow["plugin"]["registration_errors"]},
            "config": {k: flow["setup"][k] for k in ("runtime-config", "diagnostics")},
        },
        "time": when.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
    }


def all_counts(d):
    if isinstance(d, dict):
        for k, v in d.items():
            if k == "up":
                yield v
            else:
                yield from all_counts(v)


def observations(folder):
    """Keep independent diagnostics out of the two 52-cell totals."""
    path = folder / "evidence.json"
    if not path.is_file():
        return None
    evidence = json.loads(path.read_text())
    stamp = datetime.fromisoformat(evidence["checked_at"])
    if not stamp.tzinfo:
        raise ValueError("Missing observation timezone")

    def select(obj, keys):
        selected = {k: obj[k] for k in keys}
        if any(type(v) not in (int, bool) for v in selected.values()):
            raise ValueError("Expected numeric diagnostic")
        return selected

    result = select(
        evidence, ("manager_monitor", "entry_no_log_checks", "live_settings_match", "active")
    )
    result["time"] = stamp.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    result["priority"] = {
        when: select(
            evidence["priority"][when], ("runtime-config", "diagnostics", "registration_errors")
        )
        for when in ("before", "after")
    }
    result["cold"] = {}
    for experiment in ("cold1", "cold2", "keepalive", "traces", "pause", "coldfinal"):
        rows = [
            select(row, ("status", "ms", "up", "model", "path", "echo"))
            for row in evidence["cold"][experiment]
        ]
        if len(rows) != (7 if experiment == "traces" else 6) or not all(
            r["model"] and r["path"] and r["up"] == 1 and r["ms"] > 0 for r in rows
        ):
            raise ValueError("Incomplete cold start series")
        result["cold"][experiment] = rows
    return result


def compare(baseline, latest, variant=None):
    before = build(baseline)
    after = build(latest, variant)
    policy = json.loads((HERE / "policy.json").read_text())
    omni = json.loads((latest / "04.01-full.json").read_text())["setup"]
    manager = json.loads((latest / "08.01-full.json").read_text())["setup"]
    if (
        omni.get("policy") != policy
        or omni.get("no_log_header") is not True
        or omni.get("settle_ms") != 2500
        or omni.get("health/ping") != 200
        or omni.get("options") not in (200, 204)
        or omni.get("rpm") != 60
        or omni.get("logs/detail") != 200
        or manager.get("monitor_off") != 200
    ):
        raise ValueError("Missing privacy, readiness or queue settings")
    for group, *_ in PROJECTS:
        name = group + "-full.json"
        a, b = (json.loads((p / name).read_text()) for p in (baseline, latest))
        if datetime.fromisoformat(a["time"]) >= datetime.fromisoformat(b["time"]):
            raise ValueError("Expected a later measurement for " + group)
        if group == "01.06" and a["plugin"]["sha256"] != b["plugin"]["sha256"]:
            raise ValueError("Priority binaries differ")
    return {**after, "baseline": before, "evidence": observations(latest)}


def instruments(folder, manifest, settings):
    """Publish only whitelisted fields. Keep cold samples separate from S0."""
    series = {}
    for key in ("stock", "revised"):
        image = manifest["parent" if key == "stock" else "image"]
        for mode, count, settle in (("cold", 3, 2500), ("immediate", 1, 0)):
            batches = []
            expected_setup = {**settings, "settle_ms": settle}
            previous_end = None
            for batch in range(1, count + 1):
                path = folder / key / mode / f"cold-{batch:02}.json"
                doc = json.loads(reviewed_bytes(path))
                start, end = (datetime.fromisoformat(doc[k]) for k in ("started", "completed"))
                if (
                    doc["group"] != "04.01"
                    or doc["network"] != "none"
                    or doc["batch"] != batch
                    or doc["image"] != image
                    or doc["setup"] != expected_setup
                    or not start.tzinfo
                    or not end.tzinfo
                    or end <= start
                    or (previous_end and start < previous_end)
                    or len(doc["first"]) != 8
                ):
                    raise ValueError(f"Incomplete or mixed cold sample {path}")
                previous_end = end
                rows = []
                for sample in doc["first"]:
                    if (
                        not sample["model"]
                        or not sample["path"]
                        or sample["up"] != 1
                        or type(sample["ms"]) is not int
                        or sample["ms"] <= 0
                        or type(sample["status"]) is not int
                        or type(sample["echo"]) is not bool
                    ):
                        raise ValueError("Unexpected cold response")
                    row = {k: sample[k] for k in ("status", "echo", "up", "ms")}
                    if "followup" in sample:
                        row["followup"] = int(sample["followup"]["status"])
                    rows.append(row)
                batches.append(rows)
            series[key + "_" + mode] = batches

    guards = {}
    for mode in ("backoff", "challenge", "empty", "repeated"):
        data = json.loads(reviewed_bytes(folder / "guards" / (mode + ".json")))
        if (
            data["group"] != "04.01"
            or data["network"] != "none"
            or data["mode"] != mode
            or data["image"] != manifest["image"]
            or data["setup"] != settings
            or not reachable(data["cases"]["S0"])
        ):
            raise ValueError("Unexpected guard conditions")
        guard = data["cases"]["guard"]
        keys = ("first", "second", "next") if mode == "repeated" else ("first", "next")
        if mode == "backoff":
            keys = ("first", "next", "during", "later")
        guards[mode] = {
            k: {name: int(guard[k][name]) for name in ("status", "up", "wait") if name in guard[k]}
            for k in keys
        }
    return {"series": series, "guards": guards}


def read_trace(folder, manifest):
    path = folder / "read-trace.json"
    if not path.exists():
        return None
    trace = json.loads(reviewed_bytes(path))
    if (
        trace["parent"] != manifest["parent"]
        or trace["network"] != "none"
        or trace["image"] in (manifest["image"], manifest["parent"])
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", trace["image"])
    ):
        raise ValueError("Expected a separate trace image")
    result = {}
    for name in ("ready", "immediate"):
        batches = trace[name]
        if len(batches) != 2 or any(len(b["first"]) != 8 for b in batches):
            raise ValueError("Incomplete trace")
        result[name] = []
        for batch in batches:
            for item in batch["first"]:
                row = {
                    k: item[k]
                    for k in ("status", "up", "declared", "read", "parsed_input", "ms", "echo")
                }
                if (
                    row["up"] != 1
                    or type(row["echo"]) is not bool
                    or any(type(v) is not int or v < 0 for k, v in row.items() if k != "echo")
                ):
                    raise ValueError("Invalid diagnostic counters")
                result[name].append(row)
    return result


def rounds(baseline, latest, third):
    if __package__:
        from .omni.build import PARENT, recipe
    else:
        from omni.build import PARENT, recipe

    second = compare(baseline, latest)
    first = second.pop("baseline")
    evidence = second.pop("evidence")
    manifest = json.loads(reviewed_bytes(third / "variant.json"))
    if (
        manifest["parent"] != PARENT
        or manifest["recipe"] != recipe()
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", manifest["image"])
        or manifest["image"] == PARENT
    ):
        raise ValueError("Unknown candidate image or recipe")
    final = compare(latest, third, manifest)
    final.pop("baseline")
    final.pop("evidence")
    control = json.loads((third / "04.01-full.json").read_bytes())
    revised = json.loads((third / "04.01-full-revised.json").read_bytes())
    prior = json.loads((latest / "04.01-full.json").read_bytes())
    if (
        prior["image"] != PARENT
        or prior["setup"] != control["setup"]
        or datetime.fromisoformat(prior["time"]) >= datetime.fromisoformat(revised["time"])
    ):
        raise ValueError("Expected later samples with the same settings")
    return {
        "rounds": [first, second, final],
        "evidence": evidence,
        "trace": read_trace(third, manifest),
        **instruments(third, manifest, control["setup"]),
    }


def render(baseline=HERE / "receipts", latest=HERE / "optimized", third=HERE / "round3"):
    data = json.dumps(rounds(baseline, latest, third), ensure_ascii=False, separators=(",", ":"))
    return (HERE / "page.html").read_text().replace("@@DATA@@", data.replace("<", r"\u003c"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path)
    ap.add_argument("--baseline", type=Path, default=HERE / "receipts")
    ap.add_argument("--receipts", type=Path, default=HERE / "optimized")
    ap.add_argument("--third", type=Path, default=HERE / "round3")
    options = ap.parse_args()
    options.output.write_text(render(options.baseline, options.receipts, options.third))
