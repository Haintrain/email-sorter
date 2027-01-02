// The control panel's pages. Everything from the server is shown as text, never as HTML: much of it was written by strangers.

import { bars, columns, legend } from "./charts.js";

const $main = document.getElementById("main");
const $rail = document.getElementById("rail");
let trip = 0; // counts page changes
let status = {};
let news = { total: 0, emails: null }; // mail that is not opened yet

// --- helpers -----------------------------------------------------------------------------------

/** h("button", {class: "primary", onclick: save}, "Save") */
function h(tag, options, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(options || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (["value", "checked", "disabled", "selected"].includes(name)) node[name] = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

const link = (url, ...text) => h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, ...text);

async function api(path, data) {
  const options = data && {
    method: "POST",
    headers: { "Content-Type": data instanceof Blob ? "application/zip" : "application/json", "X-Email-Sorter": "1" },
    body: data instanceof Blob ? data : JSON.stringify(data),
  };
  let response;
  try {
    response = await fetch(`/api/${path}`, options);
  } catch {
    throw new Error("The app is not running. Open Email Sorter from the Start menu.");
  }
  const answer = await response.json();
  if (!response.ok) throw Object.assign(new Error(answer.error), { code: response.status });
  return answer;
}
const ask = (path, query) => api(`${path}?${new URLSearchParams(query)}`);

/** For pages: gives up quietly if the user went to another page while the answer was on its way. */
async function load(path) {
  const mine = trip, answer = await api(path);
  if (mine !== trip) throw new Error("The user left this page");
  return answer;
}

let toastTimer;
function toast(text) {
  document.getElementById("toast").replaceChildren(h("div", {}, text));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => document.getElementById("toast").replaceChildren(), 6000);
}

/** Run something for a button: show that it is busy, and say what went wrong. */
async function busy(button, text, work) {
  const before = [...button.childNodes];
  button.disabled = true;
  if (text) button.replaceChildren(text);
  try {
    return await work();
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
    button.replaceChildren(...before);
  }
}

const number = (value) => value.toLocaleString();
const many = (count, one, more = `${one}s`) => `${number(count)} ${count === 1 ? one : more}`;
const percent = (part, whole) => (whole ? `${Math.round((part / whole) * 100)}%` : "0%");
const date = (at, options) => new Date(at * 1000).toLocaleString([], options);

function when(at) {
  if (!at) return "never";
  const day = new Date(at * 1000).toDateString();
  if (day === new Date().toDateString()) return date(at, { hour: "numeric", minute: "2-digit" });
  const recent = Date.now() / 1000 - at < 300 * 86400;
  return date(at, { day: "numeric", month: "short", year: recent ? undefined : "numeric" });
}

function span(seconds) {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return "under a minute";
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 48 * 60) return minutes % 60 && minutes < 600 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${Math.round(minutes / 60)} h`;
  return `${Math.round(minutes / 1440)} days`;
}

function dot(level) {
  const levels = status.importance || [], index = levels.indexOf(level);
  const kind = index === 0 ? "first" : index === 1 ? "second" : index === levels.length - 1 ? "last" : "";
  return h("span", { class: `dot ${kind}`, "aria-hidden": "true" });
}

// --- the rail ----------------------------------------------------------------------------------

const isHidden = (mail) => status.hidden.includes(mail.type) || status.hidden.includes(mail.importance);

function drawRail() {
  const here = location.hash || "#/";
  const item = (url, name, { count } = {}) =>
    h("a", { href: url, "aria-current": here === url ? "page" : undefined }, h("span", { class: "name" }, name), count ? h("span", { class: "count" }, number(count)) : null);
  const state = status.busy || (status.ai_problem ? "Not sorting: see Settings" : status.waiting ? "Starting…" : status.paused ? "Sorting is paused" : status.on_arrival ? "Sorting as mail arrives" : "Sorting once a day");
  $rail.classList.remove("open");
  $rail.replaceChildren(
    h("div", { class: "brand" }, h("img", { src: "/icon.svg", alt: "" }), "Email Sorter",
      h("button", { id: "menu", class: "quiet", onclick: () => $rail.classList.toggle("open") }, "Menu")),
    ...(status.ready && status.gmail
      ? [
          item("#/", "New mail", { count: news.emails?.filter((mail) => !isHidden(mail)).length }),
          item("#/unsubscribe", "Unsubscribe", { count: status.suggestions }),
          item("#/statistics", "Statistics"),
          status.junk ? item("#/junk", "All-time junk mail") : "",
          item("#/sorting", "How mail is sorted"),
          item("#/activity", "Activity"),
          item("#/settings", "Settings"),
          h("div", { class: "foot" },
            h("div", { class: "small soft", role: "status" }, state),
            h("div", { class: "row" },
              h("button", { disabled: Boolean(status.busy) || status.waiting, onclick: (e) => control(e.target, "sort") }, "Sort now"),
              h("button", { onclick: (e) => control(e.target, status.paused ? "resume" : "pause") }, status.paused ? "Resume" : "Pause"))),
        ]
      : []),
  );
}

async function control(button, action) {
  await busy(button, "", () => api("control", { action }));
  await refreshStatus();
}

async function refreshStatus() {
  status = await api("status");
  drawRail();
  document.getElementById("problem")?.replaceWith(problemNote());
}

async function refreshMail() {
  if (!status.gmail) return;
  news = await api("mail");
  drawRail();
}

function problemNote() {
  if (!status.problem) return h("div", { id: "problem", hidden: true });
  const time = status.ai_again && !status.paused && date(status.ai_again, { weekday: "short", hour: "numeric", minute: "2-digit" });
  return h("div", { id: "problem", class: "note error" }, h("span", {}, `Last problem: ${status.problem}`,
    time ? h("br") : null, time ? `The app tries again by itself after ${time}. To try now, press Sort now.` : null));
}

// --- mail --------------------------------------------------------------------------------------

let onlyType = "";

async function mailPage() {
  const rows = h("div", { id: "new-mail", class: "page" }, h("p", { class: "soft" }, "Loading…"));
  const type = h("select", { "aria-label": "Type", onchange: () => { onlyType = type.value; drawMail(); } },
    h("option", { value: "" }, "All types"), status.types.map((name) => h("option", { value: name, selected: name === onlyType }, name)));
  page("New mail", "",
    problemNote(),
    status.ai_problem ? h("div", { class: "note" }, h("span", {}, status.ai_problem), h("a", { class: "button", href: "#/settings" }, "Settings")) : null,
    h("div", { class: "filter" }, h("p", { class: "soft", id: "about-new" }, "Not opened yet. Click an email to open it in Gmail."), type),
    rows);
  if (news.emails) drawMail();
  const mine = trip;
  await refreshMail();
  if (mine === trip) drawMail();
}

function drawMail() {
  const box = document.getElementById("new-mail");
  if (!box || box.contains(document.activeElement) && document.activeElement.matches("select")) return; // not under an open menu
  const open = new Set([...box.querySelectorAll("details[open]")].map((one) => one.dataset.level));
  const all = news.emails.filter((mail) => !onlyType || mail.type === onlyType);
  const shown = all.filter((mail) => !isHidden(mail)), hidden = all.filter(isHidden);
  const sections = [...status.importance, ""].map((level) => {
    const mails = shown.filter((mail) => mail.importance === level);
    return mails.length ? h("section", { class: "card mails" }, h("h2", {}, level ? dot(level) : null, level || "Not sorted yet", h("span", { class: "soft" }, number(mails.length))), mails.map(mailRow)) : null;
  }).filter(Boolean);
  if (!sections.length) sections.push(h("section", { class: "card" }, h("h2", {}, "All clear"), h("p", { class: "soft" }, "You have opened everything that matters.")));
  if (hidden.length) {
    sections.push(h("details", { class: "card mails", "data-level": "hidden", open: open.has("hidden") },
      h("summary", {}, `Hidden from your inbox (${number(hidden.length)})`), hidden.map(mailRow)));
  }
  document.getElementById("about-new").textContent = `Not opened yet, from the last ${many(news.days, "day")}. Click an email to open it in Gmail.`
    + (news.total > news.emails.length ? ` These are the newest ${number(news.emails.length)} of ${number(news.total)}.` : "");
  box.replaceChildren(...sections);
}

function mailRow(mail) {
  const pick = (key, names, label) =>
    h("select", {
      class: "small", "aria-label": `${label} of ${mail.subject}`, title: `${label}. Changing it teaches the AI.`,
      onchange: async (e) => {
        const select = e.target;
        select.blur();
        const now = await busy(select, "", () => api("mail", { id: mail.id, [key]: select.value }));
        if (now) { Object.assign(mail, now); toast("Changed. The AI will learn from this."); }
        drawMail();
      },
    }, mail[key] ? null : h("option", { value: "", selected: true, disabled: true }, label), names.map((name) => h("option", { value: name, selected: name === mail[key] }, name)));
  return h("div", { class: "mail-row" },
    h("a", { href: mail.link, target: "_blank", rel: "noopener noreferrer" },
      h("span", {}, h("strong", {}, mail.name), mail.summary ? h("span", { class: "subject" }, `  ${mail.subject}`) : null),
      h("span", { class: mail.summary ? "summary" : "subject" }, mail.summary || mail.subject || "(no subject)")),
    h("span", { class: "when" }, when(mail.at)),
    h("span", { class: "fix" }, pick("importance", status.importance, "Importance"), pick("type", status.types, "Type"),
      h("button", { class: "quiet small", onclick: async (e) => {
        if (!(await busy(e.target, "", () => api("mail", { id: mail.id, seen: true })))) return;
        news.emails = news.emails.filter((one) => one !== mail);
        news.total -= 1;
        drawMail();
        drawRail();
      } }, "Mark read")));
}

// --- pages that are not mail -------------------------------------------------------------------

function page(title, text, ...content) {
  $main.replaceChildren(h("div", { class: "page" }, h("header", {}, h("h1", {}, title), text ? h("p", { class: "soft" }, text) : null), ...content));
}
const card = (title, ...content) => h("section", { class: "card" }, title ? h("h2", {}, title) : null, ...content);

function table(headings, rows) {
  const cell = (tag, value, i) => h(tag, { class: headings[i].startsWith("#") ? "number" : undefined }, value);
  return h("table", {},
    h("thead", {}, h("tr", {}, headings.map((name, i) => cell("th", name.replace("#", ""), i)))),
    h("tbody", {}, rows.map((row) => h("tr", {}, row.map((value, i) => cell("td", value, i))))));
}
const asTable = (headings, rows) => h("details", {}, h("summary", {}, "Show as a table"), h("div", { class: "scroll" }, table(headings, rows)));

// unsubscribe

async function unsubscribePage() {
  const all = await load("senders");
  const note = all.suggested.length + all.manual.length + all.failed.length
    ? await permissionNote("unsubscribe", "Without this, the app can only send unsubscribe emails or give you a link.", unsubscribePage) : [];
  const act = (address, action, after) => async (e) => {
    const done = await busy(e.target, action === "unsubscribe" ? "Asking…" : "", () => api("senders", { address, action }));
    if (!done) return;
    toast(after ? after(done) : "Saved");
    await unsubscribePage();
    refreshStatus().catch(() => {});
  };
  const result = (sender) => ({ unsubscribed: `Unsubscribed from ${sender.name || sender.address}`, manual: "They only offer a web page. It is listed below." })[sender.status] || `That did not work: ${sender.detail}`;
  const person = (sender, detail, ...actions) =>
    h("div", { class: "person" }, h("div", { class: "who" }, h("strong", {}, sender.name || sender.address), h("div", { class: "small soft" }, sender.address), h("div", { class: "small" }, detail)), h("div", { class: "actions" }, actions));
  const keep = (sender) => h("button", { onclick: act(sender.address, "keep", () => "Kept. It will not be suggested again.") }, "Keep");
  const section = (title, senders, draw) => (senders.length ? card(title, h("div", { class: "people" }, senders.map(draw))) : null);
  const opened = (sender) => `${many(sender.received, "email")}, ${sender.opened ? `${number(sender.opened)} opened` : "none opened"}`;
  page("Unsubscribe", "Senders you never open, with no sign that you use the service. Nothing happens until you choose.",
    ...note,
    ...[
      all.suggested.length ? null : card("No suggestions", h("p", { class: "soft" }, "New ones appear here after the daily run.")),
      section("Suggested", all.suggested, (s) => person(s, opened(s), keep(s), h("button", { class: "primary", onclick: act(s.address, "unsubscribe", result) }, "Unsubscribe"))),
      section("These need you to open their page", all.manual, (s) => person(s, "They offer no automatic way.",
        /^https:\/\//.test(s.detail) ? h("a", { class: "button", href: s.detail, target: "_blank", rel: "noopener noreferrer" }, "Open page") : null,
        h("button", { onclick: act(s.address, "done") }, "Done"), keep(s))),
      section("Did not work", all.failed, (s) => person(s, s.detail, keep(s), h("button", { onclick: act(s.address, "unsubscribe", result) }, "Try again"))),
      all.unsubscribed.length + all.keep.length
        ? card("", h("details", {}, h("summary", {}, `Unsubscribed (${all.unsubscribed.length}) and kept (${all.keep.length})`),
            table(["Sender", "Result", "#Date"], [...all.unsubscribed, ...all.keep].map((s) => [s.name ? `${s.name} (${s.address})` : s.address, s.status === "keep" ? "Kept" : "Unsubscribed", when(s.at)]))))
        : null,
    ].filter(Boolean));
}

// what the modules may do

/** A note that asks for one permission, if it is missing. It says what the module gets and where that goes. */
async function permissionNote(kind, text, done) {
  const { modules } = await load("modules");
  return modules.filter((m) => m.kind === kind && m.used && !m.allowed).map((m) =>
    h("div", { class: "note" }, h("span", {}, `${text} ${m.title} gets ${m.gets}. That goes to: ${m.goes_to}.`), permissionButton(m, done)));
}

const permissionButton = (module, done) =>
  h("button", { type: "button", onclick: (e) => busy(e.target, "", async () => {
    await api("modules", { name: module.name, allowed: !module.allowed });
    toast(module.allowed ? "Taken back. What it already brought in stays." : "Allowed");
    await refreshStatus();
    await done();
  }) }, module.allowed ? "Take back" : "Allow");

async function modulesCard(done) {
  const { modules, broken } = await load("modules");
  const row = (m) => h("div", { class: "person" }, h("div", { class: "who" }, h("strong", {}, m.title), h("span", { class: "small soft" }, m.allowed ? "  Allowed" : "  Not allowed"),
    h("div", { class: "small" }, `Gets ${m.gets}.`), h("div", { class: "small soft" }, `Goes to: ${m.goes_to}.`)), h("div", { class: "actions" }, permissionButton(m, done)));
  const others = modules.filter((m) => !m.used);
  return card("What each part may do", h("p", { class: "small soft" }, "Each connection is a part of its own. It gets nothing until you allow it, and you can take that back at any time."),
    broken.map((b) => h("div", { class: "note error" }, h("span", {}, `${b.name} does not work and was left out: ${b.problem}`))),
    h("div", { class: "people" }, modules.filter((m) => m.used).map(row)),
    others.length ? h("details", {}, h("summary", {}, `Other AIs, not in use (${others.length})`), h("div", { class: "people" }, others.map(row))) : null);
}

function dataCard() {
  const file = h("input", { type: "file", accept: ".zip", "aria-label": "Exported file" });
  return card("Your data",
    h("p", { class: "soft" }, "An export holds your settings, rules, statistics and what the app learned, in one file. Passwords and keys are not in it. Keep it private, because it names who writes to you."),
    h("div", { class: "foot" }, h("a", { class: "button", href: "/api/export", download: "" }, "Export")),
    h("label", { class: "field" }, h("span", {}, "Import an export"), file, h("span", { class: "small soft" }, "This replaces what is here. A copy of that is kept in the data folder first, and sorting is paused afterwards.")),
    h("div", { class: "foot" }, h("button", { onclick: async (e) => {
      const button = e.target;
      if (!file.files[0]) return toast("Choose the exported file first.");
      if (!button.dataset.sure) { button.dataset.sure = "1"; button.textContent = "Really replace everything?"; return; }
      if (await busy(button, "Importing…", () => api("import", file.files[0]))) { toast("Imported. Sorting is paused until you press Resume."); await route(); }
    } }, "Import")));
}

const tile = (label, value, detail) => h("div", { class: "tile" }, h("span", { class: "small soft" }, label), h("b", {}, value), h("span", { class: "small soft" }, detail));

// statistics

async function statisticsPage() {
  const data = await load("stats");
  if (!data.received) {
    page("Statistics", "", card("Not counted yet", h("p", { class: "soft" }, "The app is still counting your mail. This takes a few minutes the first time.")));
    return;
  }
  const { opening, sorted } = data;
  const two = [{ name: "Opened", color: "--series-1" }, { name: "Not opened", color: "--series-1-light" }];
  const one = [{ name: "Emails", color: "--series-1" }];
  const days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  const hour = (n) => new Date(2024, 0, 1, n).toLocaleTimeString([], { hour: "numeric" });
  const weeks = data.weeks.map((week) => ({
    label: date(week.from, { day: "numeric", month: "short" }), title: `Week from ${date(week.from, { day: "numeric", month: "long" })}`,
    parts: [week.opened, week.received - week.opened],
  }));
  const hours = data.hours.map((count, n) => ({ label: hour(n), title: `${hour(n)} to ${hour((n + 1) % 24)}`, parts: [count] }));
  const weekdays = data.weekdays.map((count, n) => ({ label: days[n].slice(0, 3), title: days[n], parts: [count] }));
  const busiest = days[data.weekdays.indexOf(Math.max(...data.weekdays))], peak = data.hours.indexOf(Math.max(...data.hours));
  const unsubscribe = (sender) =>
    sender.status === "unsubscribed" ? "Unsubscribed" : sender.status === "keep" ? "Kept"
      : h("button", { onclick: async (e) => {
          const button = e.target;
          if (!button.dataset.sure) { button.dataset.sure = "1"; button.textContent = "Really unsubscribe?"; return; }
          const done = await busy(button, "Asking…", () => api("senders", { address: sender.address, action: "unsubscribe" }));
          if (done) { button.replaceWith(done.status === "unsubscribed" ? "Unsubscribed" : "See Unsubscribe"); if (done.status !== "unsubscribed") toast(`That needs a look: ${done.detail}`); }
        } }, "Unsubscribe");

  page("Statistics", `${many(data.received, "email")} since ${date(data.since, { day: "numeric", month: "long", year: "numeric" })}, from ${many(data.senders, "sender")}. Counted ${when(data.counted_at)}.`,
    h("div", { class: "tiles" },
      tile("Emails a day", number(data.per_day), `busiest on ${busiest}s, around ${hour(peak)}`),
      tile("Opened", percent(data.opened, data.received), `${number(data.received - data.opened)} never opened`),
      opening.count ? tile("Typical time to open", span(opening.typical), `average ${span(opening.average)}, from ${many(opening.count, "email")}`)
        : tile("Typical time to open", "Soon", "measured from now on, as you open mail"),
      tile("Fewer emails a month", data.unsubscribed.per_month ? `about ${number(data.unsubscribed.per_month)}` : "0", `after unsubscribing from ${many(data.unsubscribed.senders, "sender")}`)),
    card("Emails per week", legend(two), columns(weeks, two, { every: Math.ceil(weeks.length / 7), name: "Emails per week, opened and not opened" }),
      asTable(["Week from", "#Opened", "#Not opened"], weeks.map((w) => [w.label, ...w.parts.map(number)]))),
    h("div", { class: "two" },
      card("When mail arrives: time of day", columns(hours, one, { every: 6, width: 400, name: "Emails by hour of the day" }), asTable(["Hour", "#Emails"], hours.map((w) => [w.title, number(w.parts[0])]))),
      card("When mail arrives: day of the week", columns(weekdays, one, { width: 400, name: "Emails by day of the week" }), asTable(["Day", "#Emails"], weekdays.map((w) => [w.title, number(w.parts[0])])))),
    card("Who doesn't get read", data.ignored.length
      ? h("p", { class: "soft small" }, `${many(data.ignored_count, "sender")} wrote at least 5 times and had at most 1 in 10 emails opened.${data.ignored_count > data.ignored.length ? ` The top ${data.ignored.length}:` : ""}`)
      : h("p", { class: "soft" }, "Nobody. You open mail from everyone who writes often."),
      data.ignored.length ? h("div", { class: "people" }, data.ignored.map((s) =>
        h("div", { class: "person" }, h("div", { class: "who" }, h("strong", {}, s.name), h("div", { class: "small soft" }, `${s.address} · ${many(s.received, "email")}, ${s.opened ? `${number(s.opened)} opened` : "none opened"}`)), h("div", { class: "actions" }, unsubscribe(s))))) : null),
    h("div", { class: "two" },
      card("Who writes most", table(["Sender", "#Emails", "#Opened"], data.top.map((s) => [s.name, number(s.received), percent(s.opened, s.received)]))),
      card("Who you open fastest", opening.fastest.length
        ? table(["Sender", "#Typical time"], opening.fastest.map((s) => [s.name, span(s.typical)]))
        : h("p", { class: "soft" }, `Needs at least two opened emails from the same sender${opening.since ? `, counted since ${when(opening.since)}` : ""}.`))),
    sorted.total ? h("div", { class: "two" },
      card("Sorted by type", bars(sorted.types.map((t) => ({ label: t.name, value: t.count })))),
      card("Sorted by importance", bars(sorted.importance.map((t) => ({ label: t.name, value: t.count }))),
        h("p", { class: "small soft" }, `${many(sorted.total, "email")} sorted, and you corrected ${number(sorted.corrected)}. ${number(sorted.tokens)} tokens in the last 30 days.`))) : null,
    h("p", { class: "small soft" }, "Gmail does not say when an email is opened. The app notices it within about a minute while it runs, on any device, and leaves out the ones it could not time. Reading only the notification does not count as opening, and marking as read does."),
  );
}

// all-time junk mail

async function junkPage() {
  const data = await load("junk");
  if (!data.total && data.blocked.length) {
    page("All-time junk mail", "", ...(await permissionNote("list", "There is a list of old mail in the app's data folder.", junkPage)));
    return;
  }
  if (!data.total) {
    page("All-time junk mail", "", card("No list yet", h("p", { class: "soft" }, "This page looks back at old promotions from a list in the app's data folder, and there is none. The README says what the list looks like.")));
    return;
  }
  const day = (text) => date(new Date(`${text}T00:00`) / 1000, { day: "numeric", month: "long", year: "numeric" });
  const small = innerWidth < 600, one = [{ name: "Emails", color: "--series-1" }];
  const years = data.years.map((y) => ({ label: String(y.year), parts: [y.count] }));
  const room = small ? 7 : 20; // labels that fit under the columns
  const from = (s) => (s.first === s.last ? String(s.first) : `${s.first} to ${s.last}`);

  page("All-time junk mail", "Promotions you never opened and that were over a year old when this list was made. It is not all your mail, and it changes nothing in the statistics or suggestions.",
    h("div", { class: "tiles five" },
      tile("Never opened", number(data.total), `${day(data.first)} to ${day(data.last)}`),
      tile("Senders", number(data.senders), `from ${many(data.addresses, "address", "addresses")}`),
      tile("Emails a day", number(data.per_day), "on average, from the first to the last"),
      tile("Worst day", number(data.worst_day.count), day(data.worst_day.day)),
      tile("Longest run", number(data.streak.days), `${data.streak.days === 1 ? "day" : "days in a row"} with junk, ${day(data.streak.from)} to ${day(data.streak.to)}`)),
    card("Emails per year", columns(years, one, { every: Math.ceil(years.length / room), width: small ? 400 : 860, name: "Unopened promotions per year" }),
      asTable(["Year", "#Emails"], years.map((y) => [y.label, number(y.parts[0])]))),
    card("The worst senders of all time",
      table(["Sender", "Years", "#Emails"], data.top.map((s) => [
        [h("strong", {}, s.name), h("div", { class: "small soft" }, s.sites.join(", "))], from(s), number(s.count)])),
      h("p", { class: "small soft" }, "A sender is a website. Websites that wrote under the same name count as one, so a company that changed its address is not split.")),
    card("The worst sender of each year",
      table(["Year", "Sender", "#Emails"], data.years.filter((y) => y.worst).map((y) => [String(y.year), y.worst.name, number(y.worst.count)]))),
  );
}

// how mail is sorted

async function sortingPage() {
  const data = await load("sorting");
  const hidden = new Set(data.hide);
  const lists = { types: data.types.map((row) => ({ ...row, was: row.name })), importance: data.importance.map((row) => ({ ...row, was: row.name })) };
  for (const row of [...lists.types, ...lists.importance]) row.hide = hidden.has(row.name);
  const about = h("textarea", { rows: 2, value: data.about_me }), rules = h("textarea", { rows: 4, value: data.rules });

  const editor = (key, ordered) => {
    const box = h("div", { class: "lines" });
    const draw = () =>
      box.replaceChildren(...lists[key].map((row, i) => {
        const move = (to) => () => { lists[key].splice(to, 0, ...lists[key].splice(i, 1)); draw(); };
        const fixed = ordered && i === 0;
        return h("div", { class: "line" },
          h("input", { value: row.name, "aria-label": "Name", placeholder: "Name", oninput: (e) => (row.name = e.target.value) }),
          h("textarea", { rows: 1, value: row.meaning, "aria-label": `What belongs in ${row.name || "it"}`, placeholder: "What belongs here", oninput: (e) => (row.meaning = e.target.value) }),
          fixed ? h("span", { class: "hide soft" }, "Always shown") : h("label", { class: "hide" }, h("input", { type: "checkbox", checked: row.hide, onchange: (e) => (row.hide = e.target.checked) }), "Hide"),
          h("span", { class: "moves" },
            ordered ? h("button", { class: "quiet", title: "Move up", "aria-label": `Move ${row.name} up`, disabled: i === 0, onclick: move(i - 1) }, "↑") : null,
            h("button", { class: "quiet", title: "Remove", "aria-label": `Remove ${row.name}`, onclick: () => { lists[key].splice(i, 1); draw(); } }, "✕")));
      }), h("div", {}, h("button", { onclick: () => { lists[key].push({ name: "", meaning: "", was: "", hide: false }); draw(); box.querySelectorAll(".line:last-of-type input")[0]?.focus(); } }, "Add a line")));
    draw();
    return box;
  };
  const save = async (e) => {
    const saved = await busy(e.target, "Saving…", () => api("sorting", {
      types: lists.types, importance: lists.importance, about_me: about.value, rules: rules.value,
      hide: [...lists.types, ...lists.importance.slice(1)].filter((row) => row.hide).map((row) => row.name.trim()),
    }));
    if (!saved) return;
    toast("Saved. New mail is sorted this way from now on.");
    await refreshStatus();
    await sortingPage();
  };
  page("How mail is sorted", "The names become Gmail labels. The text next to each one tells the AI what belongs there.",
    card("In your own words",
      h("label", { class: "field" }, h("span", {}, "What matters to you"), about),
      h("label", { class: "field" }, h("span", {}, "Your rules, one per line"), rules, h("span", { class: "small soft" }, "For example: Mail from my landlord is 1 Act now"))),
    card("Importance", h("p", { class: "small soft" }, "Most important first. Mail you have read moves from the first to the second. Hidden mail leaves the inbox and stays under its label."), editor("importance", true)),
    card("Types", editor("types", false)),
    h("div", {}, h("button", { class: "primary", onclick: save }, "Save")));
}

// activity

async function activityPage() {
  const data = await load("activity");
  const problems = data.log.filter((line) => / (WARNING|ERROR) /.test(line)).length;
  page("Activity", `Last full run: ${status.last_run ? date(status.last_run, { dateStyle: "medium", timeStyle: "short" }) : "never"}`,
    ...[
      problemNote(),
      card("AI use",
        h("p", {}, h("strong", {}, `${number(data.day.tokens)} tokens`), ` for ${many(data.day.emails, "email")} in the last 24 hours${data.limit ? `, of ${number(data.limit)} allowed` : ""}`),
        data.limit ? h("progress", { max: data.limit, value: Math.min(data.day.tokens, data.limit), "aria-label": "Share of the daily limit used" }) : null,
        status.limit_reached ? h("p", { class: "bad" }, "The daily limit is reached. New mail waits for the daily run.") : null,
        h("p", { class: "small soft" }, `${number(data.month.tokens)} tokens for ${many(data.month.emails, "email")} in the last 30 days.`)),
      card("Sorted lately", data.recent.length
        ? h("div", { class: "scroll" }, table(["Sender", "Subject", "Type", "Importance", "#Sorted"], data.recent.map((r) => [r.sender, r.subject, r.type, r.importance, when(r.at)])))
        : h("p", { class: "soft" }, "Nothing yet.")),
      card("", h("details", { open: problems > 0 && Boolean(status.problem) }, h("summary", {}, `Log${problems ? ` (${many(problems, "warning")})` : ""}`), h("pre", { class: "log scroll" }, data.log.join("\n") || "Empty"))),
    ].filter(Boolean));
}

// settings

function gmailForm(done) {
  const email = h("input", { type: "email", autocomplete: "off", value: status.email || "", placeholder: "you@gmail.com" });
  const password = h("input", { type: "password", autocomplete: "off", placeholder: "16 letters" });
  return h("form", { class: "card", onsubmit: (e) => {
    e.preventDefault();
    busy(e.submitter, "Signing in…", async () => {
      await api("gmail", { email: email.value, password: password.value });
      password.value = "";
      await refreshStatus();
      done();
    });
  } },
    h("h2", {}, "Gmail"),
    h("p", { class: "soft" }, "Google lets apps in with an app password, which you can take back at any time. It needs ", link("https://myaccount.google.com/security", "2-Step Verification"), ". ", link("https://myaccount.google.com/apppasswords", "Make an app password"), ", then paste it here."),
    h("label", { class: "field" }, h("span", {}, "Gmail address"), email),
    h("label", { class: "field" }, h("span", {}, "App password"), password, h("span", { class: "small soft" }, "Kept in Windows Credential Manager, never in a file. Connecting allows the app to read your mailbox, change its labels and send unsubscribe emails.")),
    h("div", { class: "foot" }, h("button", { class: "primary" }, status.gmail ? "Sign in again" : "Connect Gmail")));
}

async function aiForm(done) {
  const now = await load("ai");
  const ways = (backend) => now.choices.filter((c) => c.backend === backend).length;
  // One module can be listed more than once, for servers here and elsewhere.
  const isCurrent = (choice) => choice.backend === now.backend && (ways(choice.backend) < 2 || choice.local === now.local);
  let chosen = now.choices.findIndex(isCurrent);
  const fields = h("div", { class: "card" });
  const draw = () => {
    const choice = now.choices[chosen], { backend, url: usual } = choice, current = isCurrent(choice), uses = (what) => choice.uses.includes(what);
    const url = h("input", { value: current && now.base_url ? now.base_url : usual, placeholder: "https://api.openai.com/v1" });
    const key = h("input", { type: "password", autocomplete: "off", placeholder: current && now.has_key ? "Saved. Leave empty to keep it" : "" });
    const model = h("input", { value: current ? now.model : "", list: "models", placeholder: choice.default_model || (choice.requires.includes("model") ? "" : "The usual one") });
    const names = h("datalist", { id: "models" });
    const data = () => ({ backend, base_url: uses("url") ? url.value : "", key: key.value, model: model.value });
    if (!choice.uses.length) {
      fields.replaceChildren(h("p", { class: "soft" }, choice.about), h("div", { class: "foot" }, h("button", { class: "primary", type: "button", onclick: (e) => busy(e.target, "Saving…", async () => {
        await api("ai", { backend });
        toast("Saved. Nothing is sent to an AI.");
        await refreshStatus();
        done();
      }) }, "Use no AI")));
      return;
    }
    const needed = { class: "field" };
    fields.replaceChildren(
      ...[
        choice.found === false ? h("div", { class: "note" }, h("span", {}, "That program was not found on this PC. ", link(choice.guide, "How to install it"))) : null,
        choice.found ? h("p", { class: "small soft" }, "Found on this PC. If the try below says it is not signed in, ", h("button", { type: "button", onclick: (e) => busy(e.target, "Opening…", () => api("signin", { backend })) }, "sign in")) : null,
        uses("url") ? h("label", needed, h("span", {}, "Address"), url, usual ? null : h("span", { class: "small soft" }, "OpenAI: https://api.openai.com/v1 · Gemini: https://generativelanguage.googleapis.com/v1beta/openai · OpenRouter: https://openrouter.ai/api/v1")) : null,
        uses("key") ? h("label", needed, h("span", {}, usual ? "API key, if it has one" : "API key"), key) : null,
        h("label", needed, h("span", {}, "Model"), model, names),
        uses("url") ? h("div", {}, h("button", { type: "button", onclick: (e) => busy(e.target, "Looking…", async () => {
          const { models } = await api("models", data());
          names.replaceChildren(...models.map((name) => h("option", { value: name })));
          toast(models.length ? `Found ${many(models.length, "model")}. Click the model field to choose.` : "No list there. Type the model's name.");
        }) }, "Find models")) : null,
        h("p", { class: "small" }, `What you allow: from then on it gets ${choice.gets}. The try itself uses a made-up email.`),
        h("div", { class: "foot" }, h("button", { class: "primary", type: "button", onclick: (e) => busy(e.target, "Trying it on a made-up email…", async () => {
          const answer = await api("ai", data());
          await refreshStatus();
          toast(`It works. A bill due tomorrow was sorted as ${answer.importance}, ${answer.type}.`);
          done();
        }) }, "Try it, allow it and save")),
      ].filter(Boolean));
  };
  const options = h("div", { class: "options", role: "radiogroup", "aria-label": "AI" }, now.choices.map(({ title, about, found }, i) =>
    h("label", { class: "option" }, h("input", { type: "radio", name: "ai", checked: i === chosen, onchange: () => { chosen = i; draw(); } }),
      h("span", {}, h("strong", {}, title), h("div", { class: "small soft" }, about)),
      found ? h("span", { class: "small soft" }, "Installed") : h("span"))));
  if (chosen < 0) chosen = 0;
  draw();
  return h("section", { class: "card" }, h("h2", {}, "AI"), options, fields);
}

async function optionsForm(done) {
  const now = await load("options");
  const pick = (name, rows, value) => rows.map(([id, title, text]) =>
    h("label", { class: "check" }, h("input", { type: "radio", name, value: id, checked: id === value }), h("span", {}, title, h("div", { class: "small soft" }, text))));
  const form = h("form", { class: "card", onsubmit: (e) => {
    e.preventDefault();
    const given = new FormData(form);
    busy(e.submitter, "Saving…", async () => {
      await api("options", {
        on_arrival: given.get("pace") === "arrival", daily_tokens: Number(given.get("tokens") || 0),
        read_clears_urgent: given.has("clear"), unsubscribe: given.get("unsubscribe"),
      });
      toast("Saved");
      await refreshStatus();
      done?.();
    });
  } },
    h("h2", {}, "Sorting"),
    pick("pace", [["arrival", "As mail arrives", "Within a minute or two. About 1,750 tokens for an email that comes alone."], ["daily", "Once a day", "About 450 tokens per email, because many are sorted together."]], now.on_arrival ? "arrival" : "daily"),
    h("label", { class: "field" }, h("span", {}, "Most tokens in 24 hours"), h("input", { name: "tokens", type: "number", min: 0, step: 1, value: now.daily_tokens }), h("span", { class: "small soft" }, "After this, new mail waits for the daily run. 0 means no limit.")),
    h("label", { class: "check" }, h("input", { type: "checkbox", name: "clear", checked: now.read_clears_urgent }), h("span", {}, `Mail I have read is no longer ${status.importance[0]}`)),
    h("h2", {}, "Unsubscribing"),
    pick("unsubscribe", [["review", "Suggest, and wait for me", "Suggestions appear under Unsubscribe."], ["auto", "Unsubscribe by itself", "From senders you never open. This cannot be undone from here."], ["off", "Do nothing", ""]], now.unsubscribe),
    h("div", { class: "foot" }, h("button", { class: "primary" }, "Save")));
  return form;
}

async function settingsPage() {
  const again = () => settingsPage();
  const [chooseAI, options, parts] = await Promise.all([aiForm(again), optionsForm(again), modulesCard(again)]);
  page("Settings", "", options, chooseAI, gmailForm(() => { toast("Signed in to Gmail"); again(); }), parts, dataCard(), h("p", { class: "small soft" }, `Email Sorter ${status.version}`));
}

// the first time

const STEPS = ["Gmail", "AI", "You", "Preview"];

async function setupPage(step) {
  if (!status.gmail) step = "Gmail";
  const next = (name) => () => { location.hash = `#/setup/${name}`; };
  const about = h("textarea", { rows: 3, value: status.about_me || "", placeholder: "For example: I'm looking for a job, and I follow a few artists" });
  const content = {
    Gmail: () => gmailForm(next("AI")),
    AI: () => aiForm(next("You")),
    You: () => card("What matters to you?",
      h("p", { class: "soft" }, "A line or two helps the AI judge what is important. You can leave this empty and change it later."), about,
      h("div", { class: "foot" }, h("button", { class: "primary", onclick: (e) => busy(e.target, "Saving…", async () => {
        const sorting = await api("sorting");
        const same = (rows) => rows.map((row) => ({ ...row, was: row.name }));
        await api("sorting", { ...sorting, types: same(sorting.types), importance: same(sorting.importance), about_me: about.value });
        await refreshStatus();
        next("Preview")();
      }) }, "Continue"))),
    Preview: () => {
      if (status.ai_problem) {
        return card("Ready", h("p", { class: "soft" }, `${status.ai_problem} New mail, unsubscribe suggestions and statistics work without it.`),
          h("div", { class: "foot" }, h("button", { class: "primary", onclick: async (e) => { await control(e.target, "resume"); location.hash = "#/"; } }, "Start")));
      }
      const result = h("div");
      return card("See it before it starts",
        h("p", { class: "soft" }, "The preview sorts up to 15 of your newest emails and changes nothing. Starting adds labels to the last 14 days of your inbox, up to 200 emails a day. It never deletes anything."),
        h("div", { class: "foot" },
          h("button", { onclick: (e) => busy(e.target, "Sorting a few emails…", async () => {
            const { emails } = await api("preview");
            result.replaceChildren(emails.length ? table(["Sender", "Summary", "Type", "Importance"], emails.map((m) => [m.name, m.summary || m.subject, m.type, m.importance])) : "There is no new mail to sort.");
          }) }, "Show a preview"),
          h("button", { class: "primary", onclick: async (e) => { await control(e.target, "resume"); location.hash = "#/"; toast("Sorting has started. The first labels appear in a minute or two."); } }, "Start sorting")),
        result);
    },
  }[step];
  const made = await content();
  $main.replaceChildren(h("div", { class: "page narrow" },
    h("header", {}, h("h1", {}, "Set up Email Sorter"), h("ol", { class: "steps" }, STEPS.map((name) => h("li", { "aria-current": name === step ? "step" : undefined }, name)))), made));
}

// --- finding the way ---------------------------------------------------------------------------

const PAGES = {
  "": mailPage,
  unsubscribe: unsubscribePage,
  statistics: statisticsPage,
  junk: junkPage,
  sorting: sortingPage,
  activity: activityPage,
  settings: settingsPage,
  setup: (step) => setupPage(STEPS.includes(step) ? step : "AI"),
};

async function route() {
  const mine = ++trip;
  const [name, ...rest] = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  try {
    await refreshStatus();
    if (mine !== trip) return;
    if (!status.gmail) await setupPage("Gmail");
    else await (PAGES[name] || PAGES[""])(...rest);
    $main.focus({ preventScroll: true });
    window.scrollTo(0, 0);
    if (status.gmail && PAGES[name] !== mailPage) await refreshMail();
  } catch (error) {
    if (mine !== trip) return;
    if (error.code === 401) page("Open it from the Start menu", "For your safety, this page only works in a browser that Email Sorter opened itself. Choose Email Sorter in the Start menu.");
    else if (name || !news.emails) page("That did not work", error.message, h("div", {}, h("button", { onclick: route }, "Try again")));
    else toast(error.message);
  }
}
addEventListener("hashchange", route);
route();

setInterval(() => document.hidden || refreshStatus().catch(() => {}), 15_000);
const lookAgain = () => document.hidden || refreshMail().then(drawMail).catch(() => {});
setInterval(lookAgain, 60_000);
document.addEventListener("visibilitychange", lookAgain); // coming back from Gmail: what was opened there leaves the list
