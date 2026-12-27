// NDR Rescue ops console (vanilla JS). Polls the API every few seconds for a live view.
const $ = (id) => document.getElementById(id);
const state = { selected: null, tenant: "", token: localStorage.getItem("opsToken") || "", detail: null };

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(state.token ? { "X-Ops-Token": state.token } : {}) };
  const r = await fetch(path, { ...opts, headers: { ...headers, ...(opts.headers || {}) } });
  if (r.status === 401) {
    const t = prompt("Ops token required");
    if (t) { state.token = t; localStorage.setItem("opsToken", t); return api(path, opts); }
  }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || r.statusText);
  return body;
}
const setHTML = (el, html) => { if (el.__html !== html) { el.innerHTML = html; el.__html = html; return true; } return false; };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const ago = (iso) => { if (!iso) return ""; const s = (Date.now() - new Date(iso)) / 1000; return s < 60 ? `${Math.floor(s)}s` : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86400 ? `${Math.floor(s / 3600)}h` : `${Math.floor(s / 86400)}d`; };
const tm = (iso) => iso ? new Date(iso).toLocaleString([], { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "";
const LANG = { en: "EN", hinglish: "Hinglish", hi: "हिंदी", ta: "தமிழ்" };

async function loadMetrics() {
  const m = await api(`/api/ops/metrics${state.tenant ? `?tenant=${state.tenant}` : ""}`);
  const cards = [
    ["Contacted", m.contacted], ["Replied", m.reply_rate_pct != null ? `${m.reply_rate_pct}%` : "–"],
    ["Resolved", m.resolved], ["Rescued", `${m.rescued}`, true], ["Rescued %", m.rescued_pct != null ? `${m.rescued_pct}%` : "–", true],
    ["RTO confirmed", m.rto_confirmed], ["Needs ops", m.needs_ops], ["Opted out", m.opted_out],
    ["Median time to resolve", m.median_minutes_to_resolve != null ? `${m.median_minutes_to_resolve} min` : "–"],
    ["₹ / rescued", m.cost.per_rescued_inr != null ? `₹${m.cost.per_rescued_inr}` : "–", true],
    ["RTO cost avoided (est.)", `₹${(m.est_rto_cost_avoided_inr || 0).toLocaleString("en-IN")}`],
  ];
  setHTML($("metrics"), cards.map(([l, v, hl]) => `<div class="metric ${hl ? "hl" : ""}"><div class="v">${esc(v)}</div><div class="l">${esc(l)}</div></div>`).join(""));
}

async function loadTenants() {
  const [cfg, ts] = await Promise.all([api("/api/ops/config"), api("/api/ops/tenants")]);
  const sel = $("tenant");
  sel.innerHTML = `<option value="">All tenants</option>` + ts.map((t) => `<option value="${t.id}">${esc(t.label)} · ${t.id} (${t.conversations})</option>`).join("");
  sel.value = state.tenant;
  state.defaultTenant = cfg.default_tenant;
  $("live").title = `LLM: ${cfg.llm_enabled ? cfg.llm_model : "off (deterministic)"} · eval hooks: ${cfg.eval_hooks} · now ${cfg.now_ist}`;
}

async function loadBrands() {
  const b = await api("/api/ops/brands");
  const names = ["Bewakoof", "Bombay Shaving Co", "Lenskart Lite", "Mamaearth", "Plum", "Snitch", "Sugar Cosmetics", "The Souled Store", "Wakefit", "boAt", ...Object.keys(b.brands || {})];
  $("fBrand").innerHTML = `<option value="">All brands</option>` + [...new Set(names)].sort().map((n) => `<option>${esc(n)}</option>`).join("");
}

async function loadList() {
  const p = new URLSearchParams();
  const add = (k, v) => v && p.set(k, v);
  add("q", $("q").value.trim()); add("status", $("fStatus").value); add("reason", $("fReason").value);
  add("language", $("fLang").value); add("mode", $("fMode").value); add("brand", $("fBrand").value); add("tenant", state.tenant);
  if ($("fAttn").checked) p.set("attention", "true");
  const d = await api(`/api/ops/conversations?${p}`);
  $("count").textContent = `${d.total} conversation${d.total === 1 ? "" : "s"}${d.total > d.items.length ? ` (showing ${d.items.length})` : ""}`;
  const changed = setHTML($("list"), d.items.map((c) => `
    <li data-id="${c.id}" class="${c.id === state.selected ? "sel" : ""}">
      <div class="l1"><span>${c.needs_attention ? '<span class="attn">● </span>' : ""}${esc(c.awb)} <span class="muted small">${esc(c.brand || "")}</span></span><span class="muted small">${ago(c.updated_at)}</span></div>
      <div><span class="tag st-${c.status}">${c.status.replace(/_/g, " ")}</span><span class="tag">${esc(c.reason_code?.replace(/_/g, " ").toLowerCase())}</span><span class="tag">${LANG[c.language] || c.language}</span>${c.mode === "human" ? '<span class="tag" style="background:#dbeafe">👤 human</span>' : ""}</div>
      <div class="l2">${c.last_sender ? `<b>${c.last_sender}:</b> ` : ""}${esc(c.last_message)}</div>
    </li>`).join(""));
  if (changed) document.querySelectorAll("#list li").forEach((li) => (li.onclick = () => select(li.dataset.id)));
}

async function select(id) {
  state.selected = id;
  document.querySelectorAll("#list li").forEach((li) => li.classList.toggle("sel", li.dataset.id === id));
  $("tmsView").innerHTML = "";
  await loadDetail(true);
}

function kv(obj) { return Object.entries(obj).map(([k, v]) => `<div>${esc(k)}</div><div>${esc(v)}</div>`).join(""); }

async function loadDetail(scroll = false) {
  if (!state.selected) return;
  let d;
  try {
    d = await api(`/api/ops/conversations/${state.selected}`);
  } catch (e) {
    if (/not found/i.test(e.message)) {
      state.selected = null;
      $("conv").classList.add("hidden"); $("side").classList.add("hidden"); $("empty").classList.remove("hidden");
      return;
    }
    throw e;
  }
  state.detail = d;
  const c = d.conversation, n = d.ndr;
  $("empty").classList.add("hidden"); $("conv").classList.remove("hidden"); $("side").classList.remove("hidden");
  $("cTitle").textContent = `${c.awb} · ${n.brand || ""}`;
  $("cSub").innerHTML = `<span class="tag st-${c.status}">${c.status.replace(/_/g, " ")}</span> ${c.mode === "human" ? `👤 ${esc(c.assignee || "human")}` : "🤖 bot"} · ${esc(c.reason_code)} · ${LANG[c.language] || c.language} · ${esc(c.id)}`;
  $("cCustomer").href = c.customer_chat_url;
  $("btnTake").classList.toggle("hidden", c.mode === "human");
  $("btnRelease").classList.toggle("hidden", c.mode !== "human");
  const box = $("msgs");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  setHTML(box, d.messages.map((m) => {
    const cls = m.direction === "in" ? "customer" : m.sender;
    const who = m.direction === "in" ? "customer" : m.sender === "agent" ? `agent ${m.meta?.agent || ""}` : "bot";
    return `<div class="m ${cls}">${esc(m.text)}<div class="meta">${who} · ${tm(m.created_at)}${m.meta?.kind ? ` · ${m.meta.kind}` : ""}</div></div>`;
  }).join(""));
  if (scroll || atBottom) box.scrollTop = box.scrollHeight;

  const a = n.address || {};
  setHTML($("ship"), kv({
    "Reason": n.reason_code, "Courier remark": n.courier_remark, "Attempt": `#${n.attempt_no} · ${tm(n.attempted_at)}`,
    "Payment": `${n.payment_mode} ₹${n.cod_amount}`, "Customer": n.customer?.name, "Phone": n.customer?.phone,
    "Pref. language": n.customer?.preferred_language || "—", "Address": `${a.line1 || ""}, ${a.city || ""} ${a.pincode || ""}`,
    "Items": (n.items || []).map((i) => `${i.qty}× ${i.name}`).join(", "),
  }));
  const o = c.outcome || {};
  setHTML($("outcome"), kv({
    "Outcome": o.action || "—", ...(o.date ? { "Re-attempt": `${o.date} ${o.slot}` } : {}), ...(o.pincode ? { "New address": `${o.line1}, ${o.landmark || ""} ${o.pincode}` } : {}),
    ...(o.payment_link ? { "Payment link": o.payment_link } : {}), "Draft": Object.keys(c.draft || {}).length ? JSON.stringify(c.draft) : "—",
    "Reminders": c.reminders, "Resolved at": tm(c.resolved_at) || "—", "Close reason": c.close_reason || "—",
  }));
  setHTML($("timeline"), d.timeline.map((e) => {
    const bad = /REJECTED|DEFERRED|FAILED|SAFETY|HANDED/.test(e.type);
    const tms = e.type.startsWith("TMS_");
    const other = e.conversation_id && e.conversation_id !== c.id ? " (other conversation)" : "";
    return `<li class="${bad ? "bad" : tms ? "tms" : ""}"><span class="ev">${esc(e.type)}</span> <span class="muted">${tm(e.created_at)}${other}</span><div class="d">${e.detail ? esc(JSON.stringify(e.detail)) : ""}</div></li>`;
  }).join(""));
  setHTML($("writes"), d.tms_writes.length ? `<table class="w">${d.tms_writes.map((w) => `<tr><td><b>${esc(w.action)}</b><br><code>${esc(w.idempotency_key)}</code></td><td>${esc(w.status)}<br>${w.attempts} attempt(s)</td></tr>`).join("")}</table>` : '<span class="muted">No writes yet</span>');
}

async function refresh() {
  try {
    await Promise.all([loadMetrics(), loadList(), state.selected ? loadDetail() : null]);
    $("live").textContent = "● live"; $("live").style.color = "#5eead4";
  } catch (e) {
    $("live").textContent = "● offline"; $("live").style.color = "#fca5a5";
  }
}

// ---- actions
$("btnTake").onclick = async () => { await api(`/api/ops/conversations/${state.selected}/takeover`, { method: "POST", body: JSON.stringify({ agent: agentName() }) }); loadDetail(); };
$("btnRelease").onclick = async () => { await api(`/api/ops/conversations/${state.selected}/release`, { method: "POST", body: JSON.stringify({ agent: agentName() }) }); loadDetail(); };
$("btnClose").onclick = async () => { if (confirm("Close this conversation?")) { await api(`/api/ops/conversations/${state.selected}/close`, { method: "POST", body: JSON.stringify({ agent: agentName() }) }); loadDetail(); } };
function agentName() { let n = localStorage.getItem("opsAgent"); if (!n) { n = prompt("Your name (shown in the audit trail)", "ops") || "ops"; localStorage.setItem("opsAgent", n); } return n; }

async function sendAgent(force = false) {
  const text = $("agentText").value.trim();
  if (!text) return;
  $("warn").classList.add("hidden");
  try {
    await api(`/api/ops/conversations/${state.selected}/messages`, { method: "POST", body: JSON.stringify({ text, agent: agentName(), force }) });
    $("agentText").value = "";
    loadDetail(true);
  } catch (e) {
    $("warn").innerHTML = `${esc(e.message)} ${/promise/i.test(e.message) ? '<button class="tiny ghost" id="forceSend">Send anyway (approved)</button>' : ""}`;
    $("warn").classList.remove("hidden");
    const f = $("forceSend"); if (f) f.onclick = () => sendAgent(true);
  }
}
$("btnSend").onclick = () => sendAgent();
$("agentText").addEventListener("keydown", (e) => { if (e.key === "Enter") sendAgent(); });

document.querySelectorAll(".manual button[data-act]").forEach((b) => (b.onclick = async () => {
  const action = b.dataset.act;
  const body = { action, agent: agentName() };
  if (action === "reattempt") Object.assign(body, { date: $("mDate").value, slot: $("mSlot").value });
  if (action === "address_update") Object.assign(body, { line1: $("mLine1").value, landmark: $("mLandmark").value, pincode: $("mPin").value });
  if (action === "rto") { if (!confirm("Confirm RTO in the TMS?")) return; body.reason = "Confirmed by NDR desk"; }
  $("mResult").textContent = "Writing to TMS…";
  try {
    const r = await api(`/api/ops/conversations/${state.selected}/actions`, { method: "POST", body: JSON.stringify(body) });
    $("mResult").textContent = r.ok ? "✅ Written to TMS" : `❌ ${r.error_code || ""} ${r.error || ""}${r.pending ? " (queued for retry)" : ""}`;
  } catch (e) { $("mResult").textContent = `❌ ${e.message}`; }
  loadDetail();
}));

$("btnTms").onclick = async () => {
  $("tmsView").textContent = "Loading from TMS…";
  try {
    const s = await api(`/api/ops/conversations/${state.selected}/tms`);
    $("tmsView").innerHTML = `<div class="kv">${kv({ "TMS status": s.status, "Next attempt": s.next_attempt ? `${s.next_attempt.date} ${s.next_attempt.slot}` : "—", "Payment": s.payment_mode, "Opted out": s.opted_out })}</div>
      <ol class="timeline" style="margin-top:6px">${(s.timeline || []).map((e) => `<li class="tms"><span class="ev">TMS · ${esc(e.event)}</span> <span class="muted">${tm(e.at)}</span><div class="d">${esc(e.detail)}</div></li>`).join("")}</ol>`;
  } catch (e) { $("tmsView").textContent = e.message; }
};

$("btnSim").onclick = () => $("dlgSim").showModal();
$("simGo").onclick = async (ev) => {
  ev.preventDefault();
  const f = new FormData($("simForm"));
  const body = { customer_name: f.get("customer_name") || "Demo Customer", tenant: state.tenant || undefined };
  if (f.get("awb")) body.awb = f.get("awb"); else body.reason_code = f.get("reason_code");
  if (f.get("language")) body.language = f.get("language");
  try {
    const r = await api("/api/ops/simulate", { method: "POST", body: JSON.stringify(body) });
    $("dlgSim").close();
    window.open(r.customer_chat_url, "_blank");
    await refresh(); select(r.conversation_id);
  } catch (e) { alert(e.message); }
};
$("btnConnect").onclick = () => $("dlgConnect").showModal();
$("connGo").onclick = async (ev) => {
  ev.preventDefault();
  try {
    const r = await api("/api/ops/tenants", { method: "POST", body: JSON.stringify({ api_key: $("connKey").value.trim() || null, label: "console" }) });
    $("dlgConnect").close(); state.tenant = r.tenant_id; await loadTenants(); refresh();
  } catch (e) { alert(e.message); }
};
$("btnPoll").onclick = async () => { try { const r = await api(`/api/ops/poll?max_pages=2${state.tenant ? `&tenant=${state.tenant}` : ""}`, { method: "POST" }); alert(`Pulled ${r.new} new NDRs, contacted ${r.started}`); refresh(); } catch (e) { alert(e.message); } };
$("btnRemind").onclick = async () => {
  if (!state.selected) { alert("Select a conversation first: this skips the reminder timer for that conversation only."); return; }
  const r = await api(`/api/ops/scheduler/run?force=true&conversation_id=${state.selected}`, { method: "POST" });
  alert(`Reminders sent: ${r.reminders}, handed to ops: ${r.handoffs}`); refresh();
};
$("tenant").onchange = (e) => { state.tenant = e.target.value; refresh(); };
["q", "fStatus", "fReason", "fLang", "fMode", "fBrand", "fAttn"].forEach((id) => $(id).addEventListener(id === "q" ? "input" : "change", () => loadList()));

(async () => {
  await loadTenants().catch(() => {});
  await loadBrands().catch(() => {});
  await refresh();
  setInterval(refresh, 4000);
  setInterval(() => loadTenants().catch(() => {}), 30000);
})();
