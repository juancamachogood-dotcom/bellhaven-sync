"use strict"
const $ = (id) => document.getElementById(id)
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        ch
      ],
  )
const show = (value) => esc(value || "—")
const money = (x) =>
  Number(x).toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  })
const short = (id) => (id ? "…" + id.slice(-6) : "")
const link = (url, text) =>
  '<a href="' +
  esc(url) +
  '" target="_blank" rel="noopener noreferrer">' +
  esc(text) +
  " ↗</a>"
const crmLink = (id, text = "Open CRM") =>
  id ? link("/crm/" + encodeURIComponent(id), text) : ""
const labels = {
  pending: "Review queue",
  history: "History",
  report: "All facilities",
}
const fieldNames = {
  name: "Name",
  billing_street: "Street",
  billing_city: "City",
  billing_state: "State",
  billing_zip: "ZIP",
  phone: "Phone",
  care_type: "Care",
  parent_id: "Parent",
  note: "Note",
  status: "Status",
  duplicate_of_account: "Duplicate of",
  chow_current_account: "Current ID",
}
let data,
  view = "pending",
  selected = null,
  busy = false
const ident = (p) => p.id || p.site.facility_url
const title = (p) => (p.site || p.old).name
const category = (p) =>
  view === "report" ? p.label : view === "history" ? p.state : p.kind
const tone = (text) =>
  ["Confident", "approved", "Create", "Correct ZIP"].includes(text)
    ? "good"
    : [
          "Manual review",
          "CHOW",
          "Identity review",
          "Not listed",
          "Duplicate",
          "Reparent",
        ].includes(text)
      ? "warm"
      : "neutral"
const tag = (text) =>
  '<span class="tag ' + tone(text) + '">' + esc(text) + "</span>"
function notice(message = "", id = null, error = false) {
  $("notice").hidden = !message
  $("notice").className = error ? "error" : ""
  $("notice").innerHTML =
    "<div>" +
    esc(message) +
    crmLink(id, "Verify in CRM") +
    '</div><button aria-label="Dismiss">×</button>'
  $("notice").querySelector("button").onclick = () => notice()
}
function visible() {
  const query = $("query").value.trim().toLowerCase(),
    filter = $("filter").value
  return data[view].filter(
    (p) =>
      (!filter || category(p) === filter) &&
      [
        title(p),
        p.site?.city,
        p.old?.billing_city,
        p.old?.account_id,
        p.old?.name,
        p.kind,
        p.site?.zip,
      ].some((x) => x && x.toLowerCase().includes(query)),
  )
}
function resetOptions() {
  const was = $("filter").value
  const options = [...new Set(data[view].map(category))].sort()
  $("filter").innerHTML =
    '<option value="">All types</option>' +
    options.map((v) => "<option>" + esc(v) + "</option>").join("")
  $("filter").value = options.includes(was) ? was : ""
}
function render() {
  $("tabs").innerHTML = Object.keys(labels)
    .map(
      (v) =>
        '<button data-tab="' +
        v +
        '" class="' +
        (view === v ? "on" : "") +
        '">' +
        labels[v] +
        " <span>" +
        data[v].length +
        "</span></button>",
    )
    .join("")
  const rows = visible()
  const current = rows.find((p) => ident(p) === selected) || rows[0]
  selected = current ? ident(current) : null
  $("title").textContent = labels[view]
  $("count").textContent = rows.length + " shown"
  $("snapshot").textContent =
    data.report.length +
    " facilities · " +
    data.accounts +
    " accounts · " +
    data.refreshed.slice(11, 16) +
    " UTC"
  $("list").innerHTML = rows
    .map((p, i) => {
      const place = p.site
        ? p.site.city + ", " + p.site.state
        : p.old.billing_city + ", " + p.old.billing_state
      const sub =
        p.state === "applying"
          ? "Check write"
          : view === "history"
            ? p.kind
            : p.score != null
              ? p.score + " / 100"
              : "CRM only"
      return (
        '<button class="row ' +
        (ident(p) === selected ? "on" : "") +
        '" data-index="' +
        i +
        '"><strong>' +
        esc(title(p)) +
        '</strong><div class="pair">' +
        tag(category(p)) +
        '<span class="muted">' +
        esc(p.kind === "Identity review" ? short(p.old.account_id) : place) +
        " · " +
        esc(sub) +
        "</span></div></button>"
      )
    })
    .join("")
  if (current) detail(current)
  else
    $("panel").innerHTML =
      '<div class="empty"><h2>' +
      (data[view].length
        ? "No results"
        : view === "pending"
          ? "Review complete"
          : "Nothing here yet") +
      "</h2>" +
      (data[view].length
        ? "Try a different search or filter."
        : "Decisions are saved in local history.") +
      "</div>"
  $("list").querySelector(".on")?.scrollIntoView({ block: "nearest" })
  lock(busy)
}
function beforeAfter(p) {
  if (!p.fields)
    return p.hold ? '<div class="callout">' + esc(p.hold) + "</div>" : ""
  const creating = ["Create", "CHOW"].includes(p.kind)
  const info = Object.entries(p.fields)
    .map(([k, v]) => {
      const before = creating
        ? "New account"
        : k === "parent_id"
          ? p.old.parent_name || "No parent"
          : p.old[k]
      const after = k === "parent_id" ? "Bellhaven Senior Living" : v
      return (
        '<div class="diff"><span class="muted">' +
        esc(fieldNames[k] || k) +
        "</span><span>" +
        show(before) +
        '</span><span class="arrow">→</span><b>' +
        show(after) +
        "</b></div>"
      )
    })
    .join("")
  const pointer =
    p.kind === "CHOW"
      ? '<div class="diff"><span class="muted">Old record</span><span>Current account</span><span>→</span><b>' +
        esc(p.result_id || "New account ID only") +
        "</b></div>"
      : ""
  const billing = p.old
    ? '<div class="balance">Lifetime revenue &nbsp;<b>' +
      money(p.old.lifetime_revenue) +
      "</b> &nbsp; · &nbsp; Open AR &nbsp;<b>" +
      money(p.old.outstanding_ar) +
      "</b> &nbsp; · &nbsp; " +
      esc(p.old.status) +
      "</div>"
    : ""
  return (
    '<div class="change ' +
    (p.kind === "CHOW" ? "alert" : "") +
    '"><div class="kicker">' +
    (view === "history" ? "Reviewed change" : "Proposed change") +
    "</div><p>" +
    esc(p.why) +
    "</p>" +
    info +
    pointer +
    billing +
    "</div>"
  )
}
function evidence(p, c) {
  const s = p.site,
    a = p.old || c?.account,
    pts = c?.points || {}
  if (!s)
    return (
      '<h3>Directory check</h3><p class="info">' +
      esc(a.name) +
      " · " +
      esc(
        [a.billing_street, a.billing_city, a.billing_state, a.billing_zip].join(
          ", ",
        ),
      ) +
      '</p><p class="info">' +
      esc(a.parent_name) +
      " · " +
      esc(a.care_type) +
      '</p><p class="info">No supported match across ' +
      data.report.length +
      " listed facilities. The directory cannot establish a new owner or closure.</p>" +
      link(
        "https://analyst-assessment-production.up.railway.app/communities",
        "Browse directory",
      )
    )
  const fields = [
    ["Name", s.name, a?.name, "name"],
    ["Street", s.address, a?.billing_street, "street"],
    ["ZIP", s.zip, a?.billing_zip, "zip"],
    ["Phone", s.phone, a?.phone, "phone"],
    ["City", s.city, a?.billing_city, "city"],
    ["State", s.state, a?.billing_state, "state"],
    ["Administrator", s.administrator, a?.admins?.join(", ")],
    ["Care", s.offerings.join(", "), a?.care_type],
    ["Parent", "Bellhaven Senior Living", a?.parent_name || "No parent"],
  ]
  const lines = fields
    .map(([label, web, crm, k]) => {
      const v = pts[k],
        point = !k ? "" : v == null ? "?" : v === 0 ? "0" : "+" + v
      return (
        "<tr><td>" +
        label +
        "</td><td>" +
        show(web) +
        "</td><td>" +
        show(crm) +
        '</td><td class="' +
        (v ? "yes" : "no") +
        '">' +
        point +
        "</td></tr>"
      )
    })
    .join("")
  const why =
    p.kind === "Create"
      ? "Closest CRM candidate"
      : p.kind === "Duplicate"
        ? "Duplicate candidate"
        : "CRM account"
  const head =
    '<div class="pair evidence"><h3>Evidence</h3><div class="muted">Top ' +
    p.score +
    " / 100 · Next " +
    (p.second ?? "—") +
    " · " +
    esc(p.reason) +
    "</div></div>"
  return (
    head +
    "<table><thead><tr><th>Field</th><th>Website</th><th>" +
    why +
    " " +
    esc(short(a?.account_id)) +
    "</th><th>Points</th></tr></thead><tbody>" +
    lines +
    "</tbody></table>" +
    '<p class="info muted">Points reflect normalized values. A question mark means missing data. Administrator, care and parent are context only.</p>'
  )
}
function detail(p) {
  const choices = p.choices || []
  const c = p.old
    ? choices.find((x) => x.account.account_id === p.old.account_id)
    : choices[0]
  const a = p.old || c?.account
  const links =
    (p.site ? link(p.site.facility_url, "Website") : "") +
    crmLink(
      a?.account_id,
      p.kind === "Create" ? "Closest CRM record" : "Open CRM",
    )
  const location = p.site
    ? p.site.city + ", " + p.site.state
    : p.old.billing_city + ", " + p.old.billing_state
  const others = choices
    .filter((x) => x !== c)
    .map((x) => {
      const r = x.account
      return (
        '<div class="other"><b>' +
        x.score +
        " / 100 &nbsp; " +
        esc(r.name) +
        "</b> &nbsp; " +
        crmLink(r.account_id, short(r.account_id)) +
        "<p>" +
        esc(
          [
            r.billing_street,
            r.billing_city,
            r.billing_state,
            r.billing_zip,
            r.phone,
          ]
            .filter(Boolean)
            .join(" · "),
        ) +
        "</p><p>" +
        esc(r.parent_name || "No parent") +
        " · Administrator " +
        show(r.admins?.join(", ")) +
        "</p></div>"
      )
    })
    .join("")
  const related = p.related
    ? '<div class="callout"><b>' +
      (p.kind === "Duplicate" ? "Keep " : "Current account ") +
      esc(p.related.name) +
      "</b> &nbsp; " +
      crmLink(p.related.account_id, short(p.related.account_id)) +
      "<br>" +
      show(p.related.billing_street) +
      " · " +
      show(p.related.phone) +
      " · Administrator " +
      show(p.related.admins?.join(", ")) +
      "</div>"
    : ""
  const score = c?.score == null ? "" : "<b>" + c.score + " / 100</b> &nbsp; "
  const warning =
    p.state === "applying"
      ? '<div class="callout">' +
        esc(p.error || "An earlier write is awaiting verification.") +
        "</div>"
      : ""
  const panel =
    '<div class="body"><div class="pair"><div class="links">' +
    (p.kind ? tag(p.kind) : "") +
    tag(p.label) +
    '</div><div class="links">' +
    links +
    "</div></div>" +
    "<h1>" +
    esc(title(p)) +
    '</h1><div class="subline"><div class="location">' +
    esc(location) +
    (a ? " &nbsp; · &nbsp; " + esc(a.account_id) : "") +
    "</div><div>" +
    score +
    "</div></div>" +
    warning +
    beforeAfter(p) +
    related +
    evidence(p, c) +
    (others
      ? "<details " +
        (p.reason === "Close scores" || p.kind === "Create" ? "open" : "") +
        "><summary>Other leading candidates</summary>" +
        others +
        "</details>"
      : "") +
    (p.old?.note
      ? '<p class="info">Existing note · ' + esc(p.old.note) + "</p>"
      : "") +
    "</div>"
  let foot = ""
  if (view === "pending") {
    const actions =
      p.state === "applying"
        ? '<button class="primary" data-action="retry">Check &amp; resume</button>'
        : '<button data-action="reject">Reject</button><button class="primary" data-action="approve">Approve &amp; write</button>'
    foot =
      '<div class="foot"><span class="muted">Approval updates the sandbox CRM.<br>Rejection stays in local history.</span><div class="actions">' +
      actions +
      "</div></div>"
  } else if (view === "history") {
    foot =
      '<div class="foot">' +
      tag(p.state) +
      '<span class="muted">' +
      esc(p.decided_at) +
      "</span>" +
      crmLink(p.result_id, "Verify in CRM") +
      "</div>"
  }
  $("panel").innerHTML = panel + foot
}
function lock(on) {
  busy = on
  document
    .querySelectorAll("button,input,select")
    .forEach((el) => (el.disabled = on))
}
async function load() {
  const response = await fetch("/queue", { cache: "no-store" })
  if (!response.ok)
    throw Error("Could not read the local queue. Check the terminal.")
  data = await response.json()
  resetOptions()
  render()
}
async function submit(action) {
  if (busy) return
  const id = selected,
    rows = visible(),
    index = rows.findIndex((p) => ident(p) === id),
    p = rows[index]
  const refresh = action === "refresh"
  if (!refresh && (!p || view !== "pending")) return
  notice(
    refresh
      ? "Refreshing both sources…"
      : action === "reject"
        ? "Saving rejection…"
        : "Checking live records and verifying the approved change…",
  )
  lock(true)
  try {
    const response = await fetch(refresh ? "/refresh" : "/decide", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Review-Key": data.nonce,
      },
      body: JSON.stringify({ id, action }),
    })
    const result = await response.json()
    if (!response.ok)
      throw Error(
        result.error || "Reload this page to check the current decision.",
      )
    if (!refresh) selected = rows[index + 1] ? ident(rows[index + 1]) : null
    await load()
    notice(
      refresh
        ? "Sources refreshed. No CRM writes."
        : action === "reject"
          ? title(p) + " rejected. No CRM write."
          : title(p) + " approved and verified.",
      result.result,
    )
  } catch (error) {
    notice(error.message, null, true)
    try {
      await load()
    } catch {}
  } finally {
    lock(false)
  }
}
$("tabs").onclick = (e) => {
  const tab = e.target.closest("[data-tab]")?.dataset.tab
  if (!tab || busy) return
  view = tab
  selected = null
  $("query").value = ""
  $("filter").value = ""
  resetOptions()
  render()
}
$("list").onclick = (e) => {
  const index = e.target.closest("[data-index]")?.dataset.index
  if (index != null && !busy) {
    selected = ident(visible()[index])
    render()
  }
}
$("query").oninput = $("filter").onchange = () => {
  selected = null
  render()
}
$("panel").onclick = (e) => {
  const action = e.target.closest("[data-action]")?.dataset.action
  if (action) submit(action)
}
$("refresh").onclick = () => submit("refresh")
load().catch((error) => notice(error.message, null, true))
