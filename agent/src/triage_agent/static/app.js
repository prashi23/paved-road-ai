// paved-road-ai incident viewer.
// Report fields can contain attacker-written text (log lines, event messages), so every value is
// rendered as a text node. Never use innerHTML with report data here.
"use strict";

const POLL_MS = 5000;
// The server build polls its API. The static build (make static-demo) sets data-source="static"
// on <html> and reads recorded JSON files once. All paths are relative so either works under a subpath.
const STATIC = document.documentElement.dataset.source === "static";
const URLS = STATIC ? { reports: "reports.json", meta: "meta.json" } : { reports: "reports", meta: "meta" };
const SVG_NS = "http://www.w3.org/2000/svg";

const STOP_TEXT = {
  turn_limit: "Hit the turn limit before submitting a report. This is a fallback report.",
  no_report: "The model stopped without submitting a report. This is a fallback report.",
  refused: "The model declined the request. This is a fallback report.",
};

const state = {
  reports: [],
  signature: "",
  selectedKey: null,
  renderedKey: null,
  checked: new Map(), // report key -> Set of checked next-step indexes (kept in this tab only)
  online: null,
};

const $ = (id) => document.getElementById(id);

// el("div", {class: "x"}, "text", childNode) — strings become text nodes, never HTML.
function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "class") node.className = value;
    else if (name === "vars") for (const [k, v] of Object.entries(value)) node.style.setProperty(k, v);
    else if (name === "text") node.textContent = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function reportKey(r) {
  return `${r.created_at}|${r.alert}|${r.namespace || ""}`;
}

// ---------- time ----------

function relTime(iso) {
  // Recorded incidents age forever on a static page; show when they happened instead.
  if (STATIC) return absTime(iso);
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "";
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 36) return `${h}h ago`;
  const d = Math.round(h / 24);
  if (d < 30) return `${d}d ago`;
  return absTime(iso).slice(0, 10);
}

function absTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso || "");
  return `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

function clock(epochSeconds) {
  const d = new Date(Number(epochSeconds) * 1000);
  return Number.isNaN(d.getTime()) ? "" : d.toISOString().slice(11, 16);
}

// ---------- tool call summaries (derived from the recorded output, nothing invented) ----------

function parseJSON(text) {
  try { return JSON.parse(text); } catch { return undefined; }
}

function compactArgs(name, input) {
  const args = input || {};
  if (name === "query_prometheus") {
    const range = Number(args.range_minutes) > 0 ? `range=${args.range_minutes}m` : "instant";
    return `${args.query ?? ""}  ${range}`;
  }
  return Object.entries(args)
    .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join("  ");
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function summarize(call) {
  const text = call.output_preview || "";
  if (call.is_error) return text || "error";
  if (!text) return call.output_chars ? `${call.output_chars} chars (no preview recorded)` : "empty";
  const data = parseJSON(text);

  if (call.name === "get_pod_logs" || data === undefined) {
    const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
    const notable = lines.find((l) => /\b(ERROR|FATAL|WARN|panic|Exception)\b/.test(l));
    const pick = notable || lines[lines.length - 1] || "";
    return call.name === "get_pod_logs" ? `${plural(lines.length, "line")}: ${pick}` : pick;
  }

  switch (call.name) {
    case "list_pods": {
      if (!Array.isArray(data)) break;
      const ready = data.filter((p) => p.ready).length;
      const restarts = data.reduce((sum, p) => sum + (Number(p.restarts) || 0), 0);
      const reasons = [...new Set(data.flatMap((p) => [p.waiting_reason, p.last_terminated_reason])
        .filter(Boolean))];
      return `${plural(data.length, "pod")}, ${ready} ready, ${plural(restarts, "restart")}` +
        (reasons.length ? `, ${reasons.join(", ")}` : "");
    }
    case "get_events": {
      if (!Array.isArray(data)) break;
      if (!data.length) return "no events";
      const parts = data.map((e) => `${e.reason}${e.count > 1 ? ` x${e.count}` : ""}`);
      return `${plural(data.length, "event")}: ${parts.join(", ")}`;
    }
    case "get_deploy_history": {
      const history = (data && data.history) || [];
      const last = history[history.length - 1];
      const head = `${data?.sync?.status ?? "?"} ${data?.sync?.revision ?? ""}, ${data?.health?.status ?? "?"}`;
      return last ? `${head}; last deploy ${last.deployedAt ?? ""} ${last.note ?? ""}`.trim() : head;
    }
    case "describe_deployment": {
      const r = data && data.replicas;
      const c = data && data.containers && data.containers[0];
      const limits = c?.resources?.limits;
      const lim = limits ? Object.entries(limits).map(([k, v]) => `${k} ${v}`).join(", ") : "";
      return `${r ? `${r.ready ?? 0}/${r.desired} ready` : ""}${c ? `, ${c.image}` : ""}` +
        `${lim ? `, limits ${lim}` : ""}`;
    }
    case "query_prometheus": {
      const result = data && data.result;
      if (!Array.isArray(result)) break;
      if (!result.length) return "no data";
      if (data.resultType === "matrix") {
        const v = result[0].values || [];
        const first = v[0]?.[1];
        const last = v[v.length - 1]?.[1];
        return `${plural(result.length, "series")}, ${v.length} points: ${first} to ${last}`;
      }
      return result.map((s) => s.value?.[1]).filter((x) => x !== undefined).join(", ");
    }
  }
  return text.split("\n").find((l) => l.trim()) || "";
}

function sparkline(call) {
  if (call.name !== "query_prometheus") return null;
  const data = parseJSON(call.output_preview || "");
  if (!data || data.resultType !== "matrix" || !data.result?.length) return null;
  const pts = (data.result[0].values || [])
    .map(([t, v]) => [Number(t), Number(v)])
    .filter(([t, v]) => Number.isFinite(t) && Number.isFinite(v));
  if (pts.length < 2) return null;

  const W = 160, H = 32, P = 3;
  const t0 = pts[0][0], t1 = pts[pts.length - 1][0];
  const vs = pts.map((p) => p[1]);
  const lo = Math.min(...vs), hi = Math.max(...vs);
  const x = (t) => P + ((t - t0) / (t1 - t0 || 1)) * (W - 2 * P);
  const y = (v) => H - P - ((v - lo) / (hi - lo || 1)) * (H - 2 * P);

  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("width", W);
  svg.setAttribute("height", H);
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("aria-hidden", "true");
  const line = document.createElementNS(SVG_NS, "polyline");
  line.setAttribute("points", pts.map(([t, v]) => `${x(t).toFixed(1)},${y(v).toFixed(1)}`).join(" "));
  svg.append(line);
  const dot = document.createElementNS(SVG_NS, "circle");
  const [lt, lv] = pts[pts.length - 1];
  dot.setAttribute("cx", x(lt).toFixed(1));
  dot.setAttribute("cy", y(lv).toFixed(1));
  dot.setAttribute("r", "2.5");
  svg.append(dot);

  const label = `${pts[0][1]} at ${clock(t0)} to ${lv} at ${clock(lt)} UTC`;
  return el("div", { class: "spark" }, svg, el("span", { text: label }));
}

// ---------- list ----------

function renderList() {
  const list = $("reports");
  const hadFocus = list.contains(document.activeElement);
  list.replaceChildren();

  if (!state.reports.length) {
    list.append(el("li", { class: "rail-empty", text: "Nothing yet." }));
    return;
  }

  for (const r of state.reports) {
    const key = reportKey(r);
    const selected = key === state.selectedKey;
    const warn = r.stop && r.stop !== "report_submitted";
    const button = el("button", {
      type: "button",
      class: "report-item",
      "data-key": key,
      "aria-current": selected ? "true" : "false",
      onclick: () => select(key, { focusDetail: false }),
      onkeydown: onListKey,
    },
    el("span", { class: "item-alert", text: r.alert }),
    el("span", { class: "pill", "data-c": r.confidence, text: r.confidence }),
    el("span", { class: "item-meta" },
      el("span", { class: "item-ns" },
        r.namespace || "no namespace",
        warn ? el("span", { class: "item-warn", text: ` ${r.stop}` }) : null),
      el("time", { datetime: r.created_at, title: absTime(r.created_at), "data-rel": r.created_at,
        text: relTime(r.created_at) })));
    button.setAttribute("aria-label",
      `${r.alert}${r.namespace ? ` in ${r.namespace}` : ""}, ${r.confidence} confidence, ` +
      `${relTime(r.created_at)}`);
    list.append(el("li", {}, button));
  }

  if (hadFocus) {
    const again = list.querySelector(`[data-key="${CSS.escape(state.selectedKey || "")}"]`);
    (again || list.querySelector("button"))?.focus();
  }
}

function onListKey(event) {
  const buttons = [...$("reports").querySelectorAll("button.report-item")];
  const i = buttons.indexOf(event.currentTarget);
  let next = null;
  if (event.key === "Enter" || event.key === " ") {
    // Keyboard selection also moves focus to the report, so the next Tab reads it.
    event.preventDefault();
    select(event.currentTarget.dataset.key, { focusDetail: true });
    return;
  }
  if (event.key === "ArrowDown") next = buttons[Math.min(i + 1, buttons.length - 1)];
  else if (event.key === "ArrowUp") next = buttons[Math.max(i - 1, 0)];
  else if (event.key === "Home") next = buttons[0];
  else if (event.key === "End") next = buttons[buttons.length - 1];
  if (!next) return;
  event.preventDefault();
  select(next.dataset.key, { focusDetail: false });
  $("reports").querySelector(`[data-key="${CSS.escape(next.dataset.key)}"]`)?.focus();
}

function updateRelativeTimes() {
  for (const t of document.querySelectorAll("time[data-rel]")) {
    t.textContent = relTime(t.dataset.rel);
  }
}

// ---------- detail ----------

function select(key, { focusDetail }) {
  state.selectedKey = key;
  renderList();
  renderDetail(true);
  if (focusDetail) $("detail").focus();
}

function renderDetail(animate) {
  const detail = $("detail");
  const report = state.reports.find((r) => reportKey(r) === state.selectedKey);

  if (!report) {
    state.renderedKey = null;
    if (state.online === false && !state.reports.length) return; // keep the error message
    detail.replaceChildren($("tpl-empty").content.cloneNode(true));
    return;
  }

  const key = reportKey(report);
  state.renderedKey = key;
  const calls = report.tool_calls || [];
  const stopped = report.stop && report.stop !== "report_submitted";

  const head = el("header", {},
    el("div", { class: "report-head" },
      el("h1", { class: "report-alert", id: "h-report", text: report.alert }),
      report.namespace ? el("span", { class: "report-ns", text: report.namespace }) : null,
      el("span", { class: "pill", "data-c": report.confidence, text: `${report.confidence} confidence` })),
    el("div", { class: "report-meta" },
      el("span", {}, "reported ", el("time", { datetime: report.created_at, text: absTime(report.created_at) })),
      el("span", {}, "model ", el("b", { text: report.model || "unknown" })),
      el("span", {}, "stop ", el("b", { text: report.stop || "unknown" }))),
    stopped ? el("p", { class: "stop-warn", role: "note" },
      el("strong", { text: "Fallback report. " }),
      STOP_TEXT[report.stop] || `The run ended with stop reason ${report.stop}.`) : null);

  const verdict = el("section", { class: "verdict", "data-c": report.confidence, "aria-label": "Root cause" },
    el("p", { class: "verdict-label", text: "Likely root cause" }),
    el("p", { class: "root-cause", text: report.root_cause }),
    el("p", { class: "summary", text: report.summary }));

  const root = el("article", { class: "report", "data-enter": animate ? "true" : "false",
    "aria-labelledby": "h-report" },
    head,
    verdict,
    el("div", { class: "columns" },
      el("div", { class: "side" }, nextStepsCard(report, key), evidenceCard(report, calls)),
      timelineCard(report, calls)));

  detail.replaceChildren(root);
}

function nextStepsCard(report, key) {
  const steps = report.next_steps || [];
  if (!state.checked.has(key)) state.checked.set(key, new Set());
  const done = state.checked.get(key);

  const list = el("ul", { class: "steps" });
  steps.forEach((text, i) => {
    const id = `step-${i}`;
    const box = el("input", { type: "checkbox", id, checked: done.has(i) });
    box.addEventListener("change", () => (box.checked ? done.add(i) : done.delete(i)));
    list.append(el("li", { class: "step" }, el("label", { for: id }, box, el("span", { text: text }))));
  });

  return el("section", { class: "card", "aria-labelledby": "h-steps" },
    el("div", { class: "card-head" },
      el("h2", { class: "card-title", id: "h-steps", text: "Next steps" }),
      el("span", { class: "card-note", text: "for a person to run" })),
    steps.length ? list : el("p", { class: "muted", text: "The agent suggested no next steps." }));
}

function evidenceCard(report, calls) {
  const groups = new Map();
  for (const e of report.evidence || []) {
    if (!groups.has(e.source)) groups.set(e.source, []);
    groups.get(e.source).push(e.detail);
  }
  const toolNames = new Set(calls.map((c) => c.name));

  const body = el("div", { class: "evidence" });
  for (const [source, details] of groups) {
    const traced = toolNames.has(source);
    body.append(el("div", { class: "ev-group" },
      el("h3", {},
        el("button", {
          type: "button",
          class: "ev-source",
          disabled: !traced,
          title: traced ? `Show the ${source} calls in the investigation` : null,
          onclick: () => flashCalls(source),
          text: source,
        })),
      el("ul", { class: "ev-list" }, details.map((d) => el("li", { text: d })))));
  }

  return el("section", { class: "card", "aria-labelledby": "h-evidence" },
    el("div", { class: "card-head" },
      el("h2", { class: "card-title", id: "h-evidence", text: "Evidence" }),
      el("span", { class: "card-note", text: "grouped by the tool it came from" })),
    groups.size ? body : el("p", { class: "muted", text: "No evidence was cited." }));
}

function flashCalls(name) {
  const nodes = [...document.querySelectorAll(`.call[data-tool="${CSS.escape(name)}"]`)];
  if (!nodes.length) return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  nodes[0].scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });
  nodes[0].querySelector(".call-toggle")?.focus({ preventScroll: true });
  for (const n of nodes) n.dataset.flash = "true";
  setTimeout(() => nodes.forEach((n) => delete n.dataset.flash), 1600);
}

function timelineCard(report, calls) {
  // Calls that share a turn were requested in the same model response, i.e. in parallel.
  const turns = [];
  for (const call of calls) {
    const last = turns[turns.length - 1];
    if (last && last.turn === (call.turn ?? 0)) last.calls.push(call);
    else turns.push({ turn: call.turn ?? 0, calls: [call] });
  }

  const list = el("ol", { class: "timeline" });
  turns.forEach((t, i) => {
    const parallel = t.calls.length > 1;
    list.append(el("li", { class: "turn", vars: { "--i": i } },
      el("span", { class: "turn-node", "aria-hidden": "true", text: String(i + 1) }),
      el("p", { class: "turn-head" },
        el("b", { text: `Step ${i + 1}` }),
        `: ${parallel ? `${t.calls.length} calls in parallel` : "1 call"}`),
      el("ul", { class: "calls", "data-parallel": parallel ? "true" : "false" },
        t.calls.map((c, j) => callItem(c, `${i}-${j}`)))));
  });

  const ok = !report.stop || report.stop === "report_submitted";
  list.append(el("li", { class: "turn turn-end", "data-stop": ok ? "ok" : "warn", vars: { "--i": turns.length } },
    el("span", { class: "turn-node", "aria-hidden": "true", text: ok ? "✓" : "!" }),
    el("p", { class: "turn-head end-line" },
      ok ? el("span", { class: "ok", text: "submit_report" }) : el("span", { class: "warn", text: report.stop }),
      el("span", { class: "muted", text: ok
        ? `after ${plural(turns.length, "step")} and ${plural(calls.length, "tool call")}`
        : "no structured report; fallback used" }))));

  const errors = calls.filter((c) => c.is_error).length;
  return el("section", { class: "card timeline-card", "aria-labelledby": "h-timeline" },
    el("div", { class: "card-head" },
      el("h2", { class: "card-title", id: "h-timeline", text: "Investigation" }),
      el("span", { class: "card-note", text: `${plural(calls.length, "read-only tool call")}` +
        (errors ? `, ${errors} failed` : "") })),
    calls.length ? list : el("p", { class: "no-calls", text: "The agent made no tool calls." }));
}

function callItem(call, id) {
  const bodyId = `call-${id}`;
  const preview = summarize(call);
  const toggle = el("button", {
    type: "button",
    class: "call-toggle",
    "aria-expanded": "false",
    "aria-controls": bodyId,
  },
  el("span", { class: "call-line" },
    el("span", { class: "call-name", text: call.name }),
    el("span", { class: "call-args", text: compactArgs(call.name, call.input) })),
  el("span", { class: "call-size" },
    call.is_error ? el("span", { class: "err", text: "error" }) : `${call.output_chars ?? 0} chars`),
  el("span", { class: "call-preview", text: preview }));

  const full = call.output_preview || "";
  const truncated = !call.is_error && call.output_chars > full.length;
  const body = el("div", { class: "call-body", id: bodyId, hidden: true },
    el("div", { class: "kv", text: `input ${JSON.stringify(call.input || {})}` }),
    sparkline(call),
    full ? el("pre", { class: "out", tabindex: "0", "aria-label": `${call.name} output`, text: full })
      : el("p", { class: "out-note", text: "No output preview was recorded for this call." }),
    truncated ? el("p", { class: "out-note",
      text: `showing the first ${full.length} of ${call.output_chars} characters the model saw` }) : null);

  toggle.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") !== "true";
    toggle.setAttribute("aria-expanded", String(open));
    body.hidden = !open;
  });

  return el("li", { class: "call", "data-tool": call.name, "data-error": call.is_error ? "true" : "false" },
    toggle, body);
}

// ---------- data ----------

function setStatus(online, detailText) {
  const status = $("poll-status");
  if (state.online === online) return;
  state.online = online;
  status.dataset.state = online ? "ok" : "error";
  status.textContent = online ? (STATIC ? "recorded" : "refreshes every 5s") : "offline, retrying";
  if (!online && !state.reports.length) {
    $("detail").replaceChildren(el("div", { class: "empty", role: "alert" },
      el("h1", { class: "empty-title", text: "Can't reach the agent" }),
      el("p", { text: STATIC
        ? `Could not load ${URLS.reports} (${detailText}).`
        : `GET /reports failed (${detailText}). The page retries every 5 seconds.` })));
  }
}

async function poll() {
  try {
    const resp = await fetch(URLS.reports, { headers: { Accept: "application/json" }, cache: "no-store" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const reports = await resp.json();
    const signature = JSON.stringify(reports);
    const wasOffline = state.online === false;
    setStatus(true);
    if (signature !== state.signature || wasOffline) {
      const before = new Set(state.reports.map(reportKey));
      const firstLoad = state.signature === "";
      state.signature = signature;
      state.reports = Array.isArray(reports) ? reports : [];
      if (!firstLoad) announceNew(state.reports.filter((r) => !before.has(reportKey(r))));
      const keys = state.reports.map(reportKey);
      if (!keys.includes(state.selectedKey)) state.selectedKey = keys[0] || null;
      renderList();
      if (state.renderedKey !== state.selectedKey || !state.selectedKey) renderDetail(true);
    } else {
      updateRelativeTimes();
    }
  } catch (err) {
    setStatus(false, err.message || "network error");
  } finally {
    if (!STATIC || state.online === false) setTimeout(poll, POLL_MS);
  }
}

function announceNew(added) {
  if (!added.length) return;
  const r = added[0];
  const more = added.length > 1 ? ` and ${added.length - 1} more` : "";
  $("announcer").textContent = `New triage report: ${r.alert}` +
    `${r.namespace ? ` in ${r.namespace}` : ""}, ${r.confidence} confidence${more}.`;
}

async function loadMeta() {
  const badge = $("mode");
  try {
    const resp = await fetch(URLS.meta, { cache: "no-store" });
    const meta = await resp.json();
    const demo = Boolean(meta.demo) || meta.mode === "static" || STATIC;
    badge.dataset.mode = demo ? "demo" : "live";
    badge.textContent = demo ? "Demo · recorded incidents" : "Live";
    badge.title = demo
      ? "Reports were recorded from the eval scenarios with a scripted model. No cluster or API key is in use."
      : "Showing reports from this agent's cluster.";
    badge.hidden = false;
  } catch {
    badge.hidden = true;
  }
}

loadMeta();
poll();
