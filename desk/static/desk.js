"use strict";

const $ = (id) => document.getElementById(id);
const shapes = {
  overview:
    '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  device: '<path d="M6 9V3h12v6M6 17H3V9h18v8h-3M6 14h12v7H6zM17.5 11.5h.3"/>',
  history: '<path d="M3 11a9 9 0 1 1 2.4 7.3M3 5.5V11h5.5M12 7v5l3 2"/>',
  refresh: '<path d="M3.3 10a9 9 0 0 1 15-4.4L21 8M21 3v5h-5m4.7 6a9 9 0 0 1-15 4.4L3 16m0 5v-5h5"/>',
  arrow: '<path d="M4 12h16m-6-6 6 6-6 6"/>',
  out: '<path d="m5 19 14-14M7 5h12v12"/>',
  toner:
    '<path d="M12 2c-2.5 4-7 8.3-7 12a7 7 0 0 0 14 0c0-3.7-4.5-8-7-12Z"/><path d="M8.8 14.5q.5 2.3 2.7 2.7"/>',
  layers: '<path d="m12 3 10 5-10 5L2 8l10-5ZM2 12l10 5 10-5M2 16l10 5 10-5"/>',
  file: '<path d="M6 2h8l5 5v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM13 2v6h6M8 12h7m-7 4h5"/>',
  next: '<path d="m9 6 6 6-6 6"/>',
  search: '<circle cx="10.5" cy="10.5" r="7"/><path d="m16 16 5 5"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M3 16v4h18v-4"/>',
  tool: '<path d="M13 5a5 5 0 0 1 5-2l-3 3 3 3 3-3a5 5 0 0 1-6.7 6.1L6.5 20a2 2 0 0 1-3-3l7.8-7.9A5 5 0 0 1 13 5Z"/>',
  settings:
    '<path d="M4 6h6m4 0h6M4 12h10m4 0h2M4 18h2m4 0h10"/><circle cx="12" cy="6" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="8" cy="18" r="2"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  shield: '<path d="M12 22c6-3 8-6 8-12V5l-8-3-8 3v5c0 6 2 9 8 12ZM9 12l2 2 4-5"/>',
};
function icon(name) {
  return `<svg aria-hidden="true" class="ico" viewBox="0 0 24 24">${shapes[name]}</svg>`;
}
document
  .querySelectorAll("[data-icon]")
  .forEach((el) => el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon)));
const tab = location.pathname.slice(1) || "overview";
const nav = document.querySelector(`nav a[href="${location.pathname}"]`);
nav.setAttribute("aria-current", "page");
document.title = nav.textContent + " · Print Desk";
$(tab).hidden = false;

let zone = "UTC";
let period = "12m",
  latest,
  activeRequest,
  jobPage = 1,
  jobSeq = 0,
  timer;
const fmt = new Intl.NumberFormat("en-GB");
const number = (value) => (value == null ? "—" : fmt.format(value));
const unit = (value, suffix) => (value == null ? "—" : number(value) + suffix);
const plural = (v, word) => number(v) + " " + word + (v === 1 ? "" : "s");
const escape = (s) =>
  String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
const show = (name, v) => {
  $(name).textContent = v ?? "—";
};
function when(stamp, mode = "full") {
  if (!stamp) return "—";
  const opts = { timeZone: zone };
  if (mode !== "time") Object.assign(opts, { day: "numeric", month: "short", year: "numeric" });
  if (mode !== "date") Object.assign(opts, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  return new Date(stamp * 1000).toLocaleString("en-GB", opts);
}
function date(value) {
  return value
    ? new Date(value + "T12:00:00Z").toLocaleDateString("en-GB", {
        day: "numeric",
        month: "short",
        year: "numeric",
        timeZone: "UTC",
      })
    : "—";
}
function pairs(list) {
  return list
    .map(([name, value]) => `<div><dt>${escape(name)}</dt><dd>${escape(value ?? "—")}</dd></div>`)
    .join("");
}
async function get(path, opts = {}) {
  const res = await fetch(path, { cache: "no-store", signal: AbortSignal.timeout(9000), ...opts });
  if (!res.ok) throw new Error("Server unavailable");
  return res.json();
}
function connection(c) {
  const sensor = c.sensor;
  if (c.contact === "checking")
    return ["Checking connection", "neutral", `Looking for ${c.host} on the home network.`];
  if (!sensor) {
    if (c.queue_online)
      return ["Status unavailable", "warn", "The queue is online. Waiting for the USB monitor."];
    return [
      "Printer Pi offline",
      "warn",
      c.last.observed_at
        ? "Showing the last saved printer readings."
        : `Waiting for ${c.host} to join the network.`,
    ];
  }
  if (sensor.connected === false)
    return ["USB disconnected", "warn", "The printer Pi is online. Check the USB cable and power."];
  if (!sensor.connected)
    return ["Status unavailable", "warn", "The printer Pi is online. Waiting for printer status."];
  if (sensor.reason && !sensor.reason.endsWith("-report") && !sensor.diagnostics_timeout) {
    return [
      sensor.service_code || "Check printer",
      sensor.reason.endsWith("error") ? "bad" : "warn",
      sensor.message,
    ];
  }
  if (sensor.diagnostics_timeout)
    return ["USB timeout", "warn", "Check the cable and queue before restarting the printer."];
  if (!c.queue_online)
    return ["Queue unavailable", "warn", "The monitor is online. Waiting for the print queue."];
  const states = {
    sleep: "Sleeping",
    ready: "Ready",
    printing: "Printing",
    transferring: "Transferring",
    warming: "Warming up",
    "deep-sleep": "Deep sleep",
  };
  return [
    states[sensor.state] || "Check printer",
    sensor.state === "ready" ? "good" : "info",
    { sleep: "Ready to wake when a job arrives.", ready: "Connected to the print server." }[sensor.state] ||
      sensor.message,
  ];
}
function drawStatus(c) {
  const [label, tone, text] = connection(c);
  for (const id of ["state", "device-status"]) {
    $(id).className = "badge " + tone;
    show(id, label);
  }
  show("subtitle", text);
  show("checked", c.checked_at ? "Checked " + when(c.checked_at, "time") : "Checking…");
  const d = c.last,
    usage = d.usage || {},
    cart = usage.cartridge || {};
  const level = c.sensor?.toner_percent ?? d.toner_percent;
  const stamp = d.toner_percent_at;
  const fresh = c.sensor?.toner_percent != null;
  $("level").innerHTML = level == null ? "—" : `${number(level)}<span>%</span>`;
  show("cartridge", cart.model || "Black");
  $("meter").innerHTML =
    `<svg role="img" aria-label="${level == null ? "Level unknown" : level + " percent toner remaining"}" viewBox="0 0 318 17" preserveAspectRatio="none">
    <defs><pattern id="segments" width="8" height="17" patternUnits="userSpaceOnUse"><rect width="6" height="17" rx="1.6" fill="white"/></pattern>
    <mask id="bars"><rect width="318" height="17" fill="url(#segments)"/></mask></defs>
    <g mask="url(#bars)"><rect width="318" height="17" fill="#e1e7f0"/><rect width="${(level || 0) * 3.18}" height="17" fill="#26354e"/></g></svg>`;
  show(
    "toner-note",
    fresh
      ? cart.impressions == null
        ? "Toner remaining"
        : plural(cart.impressions, "page") + " on this cartridge"
      : stamp
        ? "Last read " + when(stamp)
        : "Waiting for a toner reading",
  );
  show("impressions", number(usage.total));
  $("lifetime-list").innerHTML = pairs([
    ["Document pages", number(usage.prints)],
    ["Internal reports", number(usage.reports)],
    ["Cartridge pages", number(cart.impressions)],
  ]);
  const source = d.source === "mac" ? "Mac USB" : "Printer Pi";
  show(
    "device-note",
    text + (d.observed_at ? `  Last reading via ${source} on ${when(d.observed_at)}.` : ""),
  );
  show(
    "history-note",
    c.queue_online
      ? "Print jobs and printer commands recorded by the home server."
      : "Showing saved history. New jobs will appear when the printer Pi connects.",
  );
  if (tab !== "device") return;
  const config = d.settings || {},
    fw = d.firmware || {};
  $("device-list").innerHTML = pairs([
    ["Print server", c.host],
    ["Print queue", c.queue_online ? "Online" : "Unavailable"],
    ["USB link", unit(d.link?.speed_mbps, " Mb/s")],
    ...(c.sensor?.usb_slots_used == null
      ? []
      : [["USB job slots occupied", number(c.sensor.usb_slots_used) + " of 15"]]),
    ["Lifetime pages", number(usage.total)],
    ["Printer installed", date(usage.installed)],
    ["Firmware", fw.Main],
    ...(fw.Engine ? [["Engine version", fw.Engine]] : []),
    ["SPL version", fw.SPL],
    ["Usage read", when(d.usage_at)],
  ]);
  $("cartridge-list").innerHTML = pairs([
    ["Model", cart.model],
    ["Installed", date(cart.installed)],
    ["Black toner", unit(level, "%")],
    ["Toner read", when(stamp)],
    ["Printed pages", number(cart.impressions)],
    ["Rated yield", unit(cart.capacity, " pages")],
    ["Average coverage", unit(cart.average_coverage_percent, "%")],
    ["Toner dots used", unit(cart.used_dot_percent, "%")],
  ]);
  $("settings-list").innerHTML = pairs([
    ["Sleep after", unit(config.sleep_minutes, " min")],
    [
      "Power off after",
      config.auto_power_off === false ? "Disabled" : unit(config.power_off_minutes, " min"),
    ],
    ["Job timeout", unit(config.job_timeout_seconds, " s")],
    ["Low toner alert", config.toner_alert === false ? "Off" : unit(config.toner_alert_percent, "%")],
    ["Black density", number(config.black_density)],
    ["Altitude", config.altitude],
    ["Top offset", unit(config.top_margin_mm, " mm")],
    ["Left offset", unit(config.left_margin_mm, " mm")],
  ]);
  $("parts").innerHTML =
    [
      ["fuser", "Fuser"],
      ["transfer_roller", "Transfer roller"],
      ["pickup_roller", "Pickup roller"],
    ]
      .map(([key, title]) => {
        const p = usage.maintenance?.[key];
        return p?.rated_life && p.impressions != null
          ? `<div class="row"><span>${title}</span><span>${number(p.impressions)} / ${number(p.rated_life)}</span></div><progress aria-label="${title} usage" value="${p.impressions}" max="${p.rated_life}"></progress>`
          : "";
      })
      .join("") || "No maintenance counters available.";
  show(
    "cleaning",
    d.cleaning_available === false
      ? "This printer has no advertised USB cleaning cycle."
      : "Follow Samsung’s maintenance instructions for print quality issues.",
  );
}

function chart(stats) {
  const { bars, totals } = stats;
  const key = $("measure").value,
    monthly = stats.period === "12m";
  const values = bars.map((b) => b[key]),
    max = Math.max(2, ...values);
  const base = 10 ** Math.floor(Math.log10(max / 2));
  const step = Math.ceil(max / 2 / base) * base;
  const html = [0, 1, 2].map(
    (i) => `<div class="gridline ${i ? "" : "base"}"><span class="tick">${number(i * step)}</span></div>`,
  );
  bars.forEach((b, i) => {
    const day = new Date(b.date + "T12:00:00Z");
    const tickText = monthly
      ? day.toLocaleString("en-GB", { month: "short", timeZone: "UTC" })
      : bars.length === 7
        ? day.toLocaleString("en-GB", { weekday: "short", timeZone: "UTC" })
        : day.getUTCDate();
    let tick = bars.length === 30 && i % 5 !== 0 && i !== 29 ? "" : tickText;
    if (monthly && i % 2 && window.innerWidth < 435) tick = "";
    const heading = monthly ? tickText + " " + day.getUTCFullYear() : date(b.date);
    const detail = plural(b.pages, "page") + " · " + plural(b.jobs, "job");
    html.push(`<button type="button" class="column ${i < bars.length / 4 ? "start" : i >= bars.length * 0.75 ? "end" : ""}" aria-label="${heading}, ${detail}">
      <span class="fill ${b[key] ? "" : "zero"}"></span><span class="abscissa">${tick}</span>
      <span class="tooltip" aria-hidden="true"><b>${heading}</b>${detail}</span></button>`);
  });
  const box = $("chart");
  // Use DOM style properties so the app does not need inline CSS permissions.
  const signature = JSON.stringify([stats.period, key, bars, innerWidth < 435]);
  if (box.signature === signature) return;
  box.signature = signature;
  box.innerHTML = `<div class="graph">${html.join("")}</div>`;
  box.querySelectorAll(".column").forEach((el) => {
    // Safari doesn't focus a button when tapped. Keep its values open until blur.
    el.addEventListener("click", () => el.focus({ preventScroll: true }));
  });
  box.querySelectorAll(".gridline").forEach((el, i) => (el.style.bottom = 50 * i + "%"));
  box.querySelectorAll(".fill").forEach((el, i) => (el.style.height = (values[i] / (step * 2)) * 100 + "%"));
  $("totals").innerHTML =
    `<strong>${number(totals.pages)}</strong> ${totals.pages === 1 ? "page" : "pages"} <i></i> ${plural(totals.jobs, "job")}`;
  show("chart-date", monthly ? "Last 12 months" : stats.period === "7d" ? "Last 7 days" : "Last 30 days");
}
const states = {
  completed: ["Completed", "good"],
  canceled: ["Canceled", "neutral"],
  pending: ["Pending", "info"],
  held: ["Held", "warn"],
  processing: ["Processing", "info"],
  aborted: ["Failed", "bad"],
  stopped: ["Stopped", "bad"],
  unknown: ["Unknown", "neutral"],
};
function badge(state) {
  const [label, tone] = states[state] || states.unknown;
  return `<span class="badge ${tone}">${label}</span>`;
}
const sourceName = (j) => (j.source === "mac" ? "Mac USB" : "Printer Pi");
const isCommand = (j) => j.format === "Command";
const description = (j) =>
  ({
    Command: "Printer command",
    Raw: "Raw print",
    Document: "Document",
    PDF: "PDF document",
    JPEG: "JPEG image",
    PNG: "PNG image",
  })[j.format] || j.format;
const size = (j) =>
  j.kib == null
    ? "—"
    : j.kib >= 1024
      ? number(Math.round(j.kib / 102.4) / 10) + " MB"
      : number(j.kib) + " KB";
const pages = (j) =>
  isCommand(j) || j.pages == null || (!j.pages && j.state !== "completed") ? null : j.pages;
function jobDetails(j) {
  show("job-title", `${description(j)} · #${j.job_id}`);
  const rows = [
    ["Source", sourceName(j)],
    ["Submitted", when(j.created)],
    ["Started", when(j.started)],
    ["Finished", when(j.finished)],
    ["Duration", j.started && j.finished >= j.started ? unit(j.finished - j.started, " s") : "—"],
    ["Format", j.format],
    ["Spool size", size(j)],
  ];
  if (!isCommand(j)) rows.push(["Pages reported", number(pages(j))]);
  if (j.reason) rows.push(["Queue reason", j.reason.replaceAll("-", " ")]);
  const note = isCommand(j)
    ? "Printer commands include supply and status checks. They are excluded from print totals."
    : "Page counts come from the print queue. A completed job does not confirm physical delivery.";
  $("job-description").innerHTML =
    badge(j.state) + "<dl>" + pairs(rows) + "</dl>" + `<p class="small">${note}</p>`;
  $("detail").showModal();
}
function renderTable(id, items) {
  const root = $(id);
  root.setAttribute("aria-busy", "false");
  const sig = JSON.stringify(items);
  if (root.signature === sig) return;
  root.signature = sig;
  if (!items.length) {
    root.innerHTML = `<div class="empty">${icon("file")}${id === "results" ? "<b>No matching jobs</b>Try another search or reset the filters." : "<b>No print jobs yet</b>Jobs will appear here after the first sync."}</div>`;
    return;
  }
  root.innerHTML = `<table aria-label="${id === "results" ? "Job history" : id === "active" ? "Print queue" : "Recent jobs"}"><thead><tr>
    <th>Job</th><th>Submitted</th><th class="origin">Source</th><th class="size">Size</th><th>Pages</th><th>Status</th><th></th>
    </tr></thead><tbody>${items
      .map((j) => {
        const cmd = isCommand(j),
          p = pages(j);
        return `<tr><td><button class="file" type="button" aria-label="Details for ${escape(description(j))} #${j.job_id}">
      <span class="filemark ${cmd ? "cmd" : j.format === "PDF" ? "pdf" : ""}">${icon(cmd ? "settings" : j.format === "Raw" ? "device" : "file")}</span>
      <span class="filename">${escape(description(j))}<small>#${j.job_id}</small></span></button></td>
      <td class="stamp">${when(j.created, "date")}<span>${when(j.created, "time")}</span></td>
      <td class="origin">${sourceName(j)}</td><td class="size">${size(j)}</td>
      <td class="paper" data-unit="${p === null ? "" : p === 1 ? " page" : " pages"}">${number(p)}</td>
      <td class="status">${badge(j.state)}</td><td>${icon("next")}</td></tr>`;
      })
      .join("")}</tbody></table>`;
  root
    .querySelectorAll("tbody tr")
    .forEach((row, i) => row.addEventListener("click", () => jobDetails(items[i])));
}
function filters() {
  const params = new URLSearchParams(new FormData($("filters")));
  for (const [k, v] of [...params]) if (!v || v === "all") params.delete(k);
  return params;
}
async function loadJobs() {
  const seq = ++jobSeq,
    params = filters();
  $("export").href = "/api/jobs.csv?" + params;
  if (jobPage > 1) params.set("page", jobPage);
  history.replaceState(null, "", "/jobs" + (params.size ? "?" + params : ""));
  const data = await get("/api/jobs?" + params);
  if (seq !== jobSeq) return;
  const start = (jobPage - 1) * data.limit;
  if (start > 0 && !data.items.length) {
    jobPage = 1;
    return loadJobs();
  }
  renderTable("results", data.items);
  show(
    "showing",
    data.total
      ? `${number(start + 1)}–${number(start + data.items.length)} of ${number(data.total)}`
      : "0 results",
  );
  $("prev").disabled = jobPage < 2;
  $("next").disabled = start + data.items.length >= data.total;
}
function failed() {
  $("error").hidden = false;
  show("checked", "Unable to refresh");
  for (const v of ["state", "device-status"]) {
    show(v, "Status unavailable");
    $(v).className = "badge warn";
  }
}
function draw(d) {
  latest = d;
  zone = d.zone;
  show("zone", zone);
  $("airprint").hidden = !d.airprint_relay;
  show("relay-address", d.airprint_relay || "");
  drawStatus(d.connection);
  if (tab === "overview") {
    chart(d.stats);
    renderTable("recent", d.recent.items);
    $("queue").hidden = !d.active.total;
    if (d.active.total) {
      $("queue").querySelector("h2").textContent = d.connection.queue_online
        ? "Print queue"
        : "Last known queue";
      renderTable("active", d.active.items);
    }
  }
}
async function refresh(force = false) {
  const id = (activeRequest = Symbol());
  const btn = $("refresh");
  if (force) btn.setAttribute("aria-busy", "true");
  try {
    if (force) {
      await get("/api/refresh", { method: "POST", headers: { "X-Print-Desk": "refresh" } });
      await new Promise((resolve) => setTimeout(resolve, 700));
    }
    const [data] = await Promise.all([
      get("/api/overview?period=" + period),
      tab === "jobs" ? loadJobs() : null,
    ]);
    if (id !== activeRequest) return;
    draw(data);
    $("error").hidden = true;
    if (force) {
      show("toast", "Checking for new readings…");
      $("toast").hidden = false;
      clearTimeout(timer);
      timer = setTimeout(() => ($("toast").hidden = true), 2400);
    }
  } catch {
    if (id === activeRequest) failed();
  } finally {
    if (id === activeRequest) btn.removeAttribute("aria-busy");
  }
}
function selectPeriod(value) {
  period = value;
  document
    .querySelectorAll("[data-period]")
    .forEach((b) => b.setAttribute("aria-pressed", b.dataset.period === period));
  refresh();
}
$("refresh").onclick = () => refresh(true);
$("close").onclick = () => $("detail").close();
$("detail").addEventListener("click", (e) => {
  if (e.target !== $("detail")) return;
  const { left, right, top, bottom } = e.target.getBoundingClientRect();
  if (e.clientX < left || e.clientX > right || e.clientY < top || e.clientY > bottom) e.target.close();
});
if (tab === "jobs") {
  const form = $("filters");
  const params = new URLSearchParams(location.search);
  jobPage = Math.max(1, Math.min(1000000, parseInt(params.get("page"), 10) || 1));
  for (const k of ["q", "source", "state", "kind"]) {
    if (!params.has(k)) continue;
    const field = form.elements[k];
    if (k === "q") field.value = params.get(k).slice(0, 80);
    else if ([...field.options].some((o) => o.value === params.get(k))) field.value = params.get(k);
  }
  let debounce;
  function change(p) {
    clearTimeout(debounce);
    jobPage = p;
    loadJobs().catch(failed);
  }
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    change(1);
  });
  form.addEventListener("reset", () => setTimeout(() => change(1), 0));
  $("q").addEventListener("input", () => {
    clearTimeout(debounce);
    debounce = setTimeout(() => change(1), 200);
  });
  form.querySelectorAll("select").forEach((el) => el.addEventListener("change", () => change(1)));
  $("prev").onclick = () => change(jobPage - 1);
  $("next").onclick = () => change(jobPage + 1);
} else if (tab === "overview") {
  document
    .querySelectorAll("[data-period]")
    .forEach((b) => (b.onclick = () => selectPeriod(b.dataset.period)));
  $("measure").onchange = () => {
    if (latest) chart(latest.stats);
  };
  window.addEventListener("resize", () => {
    if (latest) chart(latest.stats);
  });
}
refresh();
setInterval(() => {
  if (!document.hidden && !$("refresh").hasAttribute("aria-busy")) refresh();
}, 10000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
