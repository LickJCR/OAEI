(() => {
  "use strict";
  const $ = id => document.getElementById("v-" + id);
  if (!$("list")) return;
  const operator = "http://127.0.0.1:18401";
  const local = location.origin === operator;
  const api = (local ? "" : operator) + "/api/versions";
  const allowOperator = local || location.origin === "http://oaei.localhost:18400";
  const esc = x => String(x ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[c]));
  const short = sha => sha ? esc(sha.slice(0, 9)) : "未选用";
  const when = time => time ? new Date(time).toLocaleString("zh-CN", {hour12:false}) : "—";
  const changed = r => r.changed || r.release_changed;
  const required = r => !r.optional || r.current;
  const incomplete = g => g.rows.some(r => required(r) && !r.target);
  const groupKeys = g => incomplete(g) ? [] : g.rows.filter(r => r.selectable && required(r)).map(r=>r.key);
  const selected = new Set(), expanded = new Set();
  let data, token = "", filter = "all", busy = false, reading = false, seq = 0;
  let rows = new Map(), groups = new Map();
  const actionable = () => !!token && !busy;
  const find = id => groups.get(id)?.name || id;
  const nameOf = r => r.names.length === 1 ? r.names[0] :
    r.members.includes("cliproxyapi-native-panel") ? "CLIProxyAPI · 含内置面板" :
    r.members.includes("cpamp-panel-mode") ? "CPA Manager Plus · 两种模式" : r.names.join(" / ");
  const aggregate = keys => {
    const affected = new Set(), repos = new Set();
    for (const k of keys) {
      affected.add(k.split(":")[0]);
      repos.add(rows.get(k)?.repo);
    }
    return {affected, repos};
  };

  function message(text, type="") {
    $("message").dataset.type = type;
    $("message").textContent = text;
  }

  function readOnly(note) {
    token = "";
    message(note, "warning");
    if (!local) {
      const link = document.createElement("a");
      link.href = operator + "/#updates";
      link.textContent = "打开 Mac 操作面板";
      $("message").append(" ", link);
    }
  }

  function status(r, frozen) {
    if (frozen) return "冻结";
    if (!r.target) return "待核验";
    if (r.current && r.changed) return "可更新";
    if (r.release_changed && !r.changed) return "标签变化";
    if (r.changed) return "上游变化";
    if (r.current) return "已同步";
    return r.optional ? "可选" : "首次获取";
  }

  function renderRow(r, g) {
    const label = status(r, g.status === "hold");
    const target = r.target || "";
    const action = r.current && r.changed ? "/compare/" + r.current + "..." + target : "/commit/" + target;
    const url = "https://github.com/" + r.repo;
    const info = r.related.map(id => {
      const sibling = rows.get(id + ":" + r.repo);
      const state = groups.get(id).status === "hold" ? "冻结" : sibling.current ? "已选用" : sibling.optional ? "可选" : "未选用";
      return '<li>' + esc(find(id)) + ' <small>· ' + state + '</small></li>';
    }).join("");
    const pin = r.current ? short(r.current) : r.baseline && r.changed ? "初见 " + short(r.baseline) : "未选用";
    return '<div class="v-row' + (selected.has(r.key) ? " picked" : "") + '">' +
      '<label class="v-part"><input type="checkbox" data-key="' + esc(r.key) + '" aria-label="' +
      esc(g.name + " · " + nameOf(r)) + '"><span><b>' + esc(nameOf(r)) + '</b>' +
      '<small>' + esc(r.role) + (r.optional ? " · 可选扩展" : "") + ' · ' + esc(r.repo) + '</small></span></label>' +
      '<div class="v-pin"><span title="' + esc(r.current || "尚未选用") + '">' + pin + '</span> → ' +
      (target ? '<a target="_blank" rel="noopener noreferrer" title="查看 GitHub 提交或差异" href="' + esc(url + action) + '">' +
        short(target) + '</a>' : '待采集') + '<small>' + esc(r.branch || "默认分支") +
      (r.release ? ' · 最新发布 ' + esc(r.release) : '') + '</small></div>' +
      '<div class="v-status"><span class="v-badge ' + (changed(r) && r.selectable ? "new" : r.current ? "live" : "") + '">' + label + '</span>' +
      (r.related.length > 1 ? '<details><summary>' + r.related.length + ' 个关联组合</summary><ul>' + info + '</ul></details>' : '') + '</div>' +
      '<div class="v-revert">' + (r.rollback ? '<button type="button" data-back="' + esc(r.key) +
         '" aria-label="回滚 ' + esc(g.name + " · " + nameOf(r)) + '">单独回滚</button><small>至 ' + short(r.previous) + '</small>' :
         '<small>暂无回滚点</small>') + '</div></div>';
  }

  function renderGroup(g, searching) {
    const isOpen = expanded.has(g.id) || searching;
    const updates = g.rows.filter(changed).length;
    const pending = groupKeys(g).length;
    const count = g.rows.filter(r => r.current).length;
    const optional = g.rows.filter(r=>r.optional && !r.current).length;
    const summary = g.status === "hold" ? "维护冻结" : incomplete(g) ? "整组待核验" : updates ? updates + " 项变化" :
      pending ? pending + " 项待获取" : count ? "已同步" : "待核验";
    const desc = g.kind + " · " + count + " 项已选用" + (optional ? " · " + optional + " 项可选" : "");
    return '<article class="v-group"><div class="v-heading">' +
      '<label class="v-group-check"><input type="checkbox" data-group="' + esc(g.id) + '" aria-label="选择整组 ' + esc(g.name) + '"></label>' +
      '<button type="button" class="v-expand" data-expand="' + esc(g.id) + '" aria-expanded="' + isOpen +
      '"><span class="v-chevron" aria-hidden="true"></span><span><b>' + esc(g.name) +
      '</b><small>' + desc + '</small></span></button>' +
      '<span class="v-badge' + (updates && g.status !== "hold" ? " new" : "") + '">' + summary + '</span>' +
      (g.undo.length ? '<button type="button" class="v-back-group" data-undo="' + esc(g.id) +
        '" title="' + esc(g.undo.map(k=>nameOf(rows.get(k))+" → "+short(rows.get(k).previous)).join("、")) +
        '">回滚上批 · ' + g.undo.length + '</button>' : '') +
      '</div><div class="v-children" ' + (isOpen ? "" : "hidden") + '>' +
      '<div class="v-row v-column-head" aria-hidden="true"><span>组件 / 来源</span><span>研究版本 → 上游提交</span><span>状态 / 影响</span><span>回滚</span></div>' +
      g.rows.map(r=>renderRow(r,g)).join("") + '</div></article>';
  }

  function controls() {
    const {affected,repos} = aggregate(selected);
    const names = [...affected].map(find);
    const scope = names.slice(0,2).join("、") + (names.length > 2 ? " 等 " + names.length + " 组" : "");
    $("count").textContent = busy ? "正在校验并切换研究版本，请稍候…" :
      selected.size ? "已选 " + selected.size + " 项 · " + repos.size + " 个仓库 · " + scope :
        "整组包含核心、管理器及已选用的扩展";
    $("count").title = names.join("、");
    $("apply").textContent = selected.size ? "更新所选 (" + selected.size + ")" : "更新所选";
    $("apply").disabled = !actionable() || !selected.size;
    $("clear").disabled = busy || !selected.size;
    $("refresh").disabled = busy || reading;
    $("list").querySelectorAll("[data-key]").forEach(el => {
      const row = rows.get(el.dataset.key);
      el.checked = selected.has(row.key);
      el.disabled = !actionable() || !row.selectable;
      el.closest(".v-row").classList.toggle("picked", el.checked);
    });
    $("list").querySelectorAll("[data-group]").forEach(el => {
      const g = groups.get(el.dataset.group), keys = groupKeys(g);
      const any = g.rows.some(r=>selected.has(r.key));
      el.checked = !!keys.length && keys.every(k=>selected.has(k));
      el.indeterminate = any && !el.checked;
      el.disabled = !actionable() || (!keys.length && !any);
    });
    $("list").querySelectorAll("[data-back],[data-undo]").forEach(b => b.disabled = !actionable());
  }

  function renderHistory() {
    $("history").innerHTML = data.events.map(e => {
      const verb = {seed:"初始源码",update:"更新",rollback:"回滚"}[e.action];
      return '<div><strong>' + verb + '</strong> · ' + esc(when(e.at)) + ' · ' + Object.keys(e.changes).length + ' 项' +
        Object.entries(e.changes).map(([k,v]) => '<div>' + esc(find(k.split(":")[0])) + ' · ' + esc(k.split(":")[1]) +
          ' <code>' + short(v.before) + ' → ' + short(v.after) + '</code></div>').join("") + '</div>';
    }).join("") || "暂无操作";
  }

  function render() {
    if (!data) return;
    const q = $("query").value.toLowerCase().trim();
    const options = [
      ["all","全部",g=>true],
      ["updates","有变化",g=>g.rows.some(changed)],
      ["sets","组合",g=>g.kind === "组合"],
      ["single","独立上游",g=>g.kind !== "组合"],
      ["back","可回滚",g=>g.undo.length]
    ];
    $("tabs").innerHTML = options.map(([id,title,test]) =>
      '<button type="button" data-filter="' + id + '" aria-pressed="' + (filter === id) + '">' +
        title + ' ' + data.groups.filter(test).length + '</button>').join("");
    const match = options.find(([id])=>id === filter)[2];
    const list = data.groups.filter(g=>match(g) && (!q || [g.name, ...g.rows.flatMap(r=>[r.repo,r.role,...r.names])].join(" ").toLowerCase().includes(q)));
    $("list").innerHTML = list.map(g=>renderGroup(g,!!q)).join("") || '<div class="v-empty">没有符合条件的记录</div>';
    controls();
  }

  function install(report) {
    const fresh = !data, diff = !fresh && data.version !== report.version;
    if (diff && selected.size && !busy) {
      selected.clear();
      message("上游、组合或研究版本有变化，已清除旧选择，请重新勾选。","warning");
    }
    data = report;
    groups = new Map(data.groups.map(g=>[g.id,g]));
    rows = new Map(data.groups.flatMap(g=>g.rows.map(r=>[r.key,r])));
    if (fresh) {
      const first = data.groups.find(g=>g.rows.some(changed)) || data.groups[0];
      if (first) expanded.add(first.id);
    }
    const alerts = [...rows.values()].filter(changed);
    const owners = new Set(alerts.flatMap(r=>r.related));
    const n = new Set(alerts.map(r=>r.repo)).size;
    $("stats").textContent = n ? n + " 个仓库有变化 · 关联 " + owners.size + " 个组合或独立上游" :
      data.repo_count + " 个仓库 · 暂无上游变化";
    const latest = [...rows.values()].map(r=>r.time).filter(Boolean).sort().pop();
    $("time").textContent = (token ? "已连接" : "只读") + " · 最近采集 " + when(latest) + " · 按默认分支提交更新，发布标签供参考";
    document.getElementById("updates-counter").textContent = n ? n + " 项" : "02";
    if (fresh || diff) {render();renderHistory();} else controls();
  }

  async function refresh(manual=false) {
    if (reading || busy) return;
    reading = true;
    const id = ++seq;
    controls();
    try {
      if (!allowOperator) throw Error();
      const res = await fetch(api + (manual ? "?refresh=1" : ""), {cache:"no-store",signal:AbortSignal.timeout(42000)});
      const intent = res.headers.get("X-OAEI-Intent");
      if (!res.ok || !intent) throw Error();
      const report = await res.json();
      if (seq !== id) return;
      if (manual || !token) message("");
      token = intent;
      install(report);
    } catch {
      if (seq !== id) return;
      readOnly("未连接到操作服务。仅可查看最近一次发布的组合状态。");
      try {
        const res = await fetch("combination-versions.json",{cache:"no-store"});
        if (!res.ok) throw Error();
        const report = await res.json();
        if (seq === id) install(report);
      } catch {
        if (!data) $("stats").textContent = "无法读取组合台账";
      }
    } finally {
      reading = false;
      controls();
    }
  }

  async function submit(action, keys) {
    if (!actionable() || !keys.length) return;
    const id = crypto.randomUUID().replaceAll("-","");
    const version = data.version;
    ++seq;
    busy = true;
    controls();
    message((action === "update" ? "准备更新 " : "准备回滚 ") + keys.length + " 项，正在等待服务器回执。");
    try {
      const res = await fetch(api, {method:"POST",headers:{"Content-Type":"application/json","X-OAEI-Intent":token},
        body:JSON.stringify({action,version,id,keys})});
      const result = await res.json();
      if (!res.ok || result.request?.id !== id) throw Error(result.error || "未收到匹配的操作回执，请先刷新。");
      selected.clear();
      install(result);
      message((action === "update" ? "已更新 " : "已回滚 ") + keys.length +
        " 项研究源码 · " + [...aggregate(keys).affected].map(find).join("、") + "。运行容器未变。","success");
    } catch (error) {
      token = "";
      selected.clear();
      message(error.message + " 请刷新并核对最近操作。","warning");
    } finally {
      busy = false;
      controls();
    }
  }

  $("list").addEventListener("change", e=>{
    if (!actionable()) return;
    const {key,group} = e.target.dataset;
    if (key) {
      if (e.target.checked) selected.add(key); else selected.delete(key);
    } else if (group) {
      const g = groups.get(group);
      if (e.target.checked && groupKeys(g).length) {
        groupKeys(g).forEach(k=>selected.add(k));
        expanded.add(group);
        const parent = e.target.closest("article");
        parent.querySelector(".v-children").hidden = false;
        parent.querySelector(".v-expand").setAttribute("aria-expanded","true");
      } else g.rows.forEach(r=>selected.delete(r.key));
    }
    controls();
  });
  $("list").addEventListener("click", e=>{
    const button = e.target.closest("button");
    if (!button) return;
    const {expand,back,undo} = button.dataset;
    if (expand) {
      const section = button.closest("article").querySelector(".v-children");
      section.hidden = !section.hidden;
      button.setAttribute("aria-expanded", !section.hidden);
      if (section.hidden) expanded.delete(expand); else expanded.add(expand);
    } else if (back) submit("rollback",[back]);
    else if (undo) submit("rollback",groups.get(undo).undo);
  });
  $("tabs").addEventListener("click", e=>{
    const f = e.target.closest("button")?.dataset.filter;
    if (f) {filter=f;render();}
  });
  $("clear").addEventListener("click",()=>{selected.clear();controls();});
  $("query").addEventListener("input",render);
  $("apply").addEventListener("click",()=>submit("update",[...selected]));
  $("refresh").addEventListener("click",()=>refresh(true));
  refresh();
  window.setInterval(()=>{if (!document.hidden) refresh();},60000);
})();
