"use strict";
// All untrusted strings are rendered via textContent (see h()); never via innerHTML.

const state = { me: null, callsOffset: 0, filters: {} };
const $ = (sel) => document.querySelector(sel);

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
// Lucide-style 24px stroke icons (MIT); inline so the CSP needs no external sources.
const ICONS = {
  mic: "M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z|M19 10v2a7 7 0 0 1-14 0v-2|M12 19v3",
  phone: "M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.7 2z",
  phoneOut: "M16 2h6v6|M22 2l-7 7|M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.7 2z",
  chart: "M3 3v18h18|M7 15l4-4 3 3 5-6",
  users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2|M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z|M22 21v-2a4 4 0 0 0-3-3.9|M16 3.1a4 4 0 0 1 0 7.8",
  rocket: "M4.5 16.5c-1.5 1.3-2 5-2 5s3.7-.5 5-2c.7-.8.7-2.1-.1-2.9a2.2 2.2 0 0 0-2.9-.1z|M12 15l-3-3a22 22 0 0 1 2-3.9A12.9 12.9 0 0 1 22 2c0 2.7-.8 7.5-6 11a22.4 22.4 0 0 1-4 2z|M9 12H4s.6-3 2-4c1.6-1.1 5 0 5 0|M12 15v5s3-.6 4-2c1.1-1.6 0-5 0-5",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z|M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
  flame: "M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.4-.5-2-1-3-1.1-2.1-.2-4 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.2.4-2.3 1-3.3.3 1.4 1.3 2.8 2.5 2.8z",
  send: "M22 2L11 13|M22 2l-7 20-4-9-9-4 20-7z",
  check: "M20 6L9 17l-5-5",
  clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z|M12 6v6l4 2",
  dollar: "M12 1v22|M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6",
  target: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z|M12 18a6 6 0 1 0 0-12 6 6 0 0 0 0 12z|M12 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4z",
  star: "M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1z",
  download: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4|M7 10l5 5 5-5|M12 15V3",
  trash: "M3 6h18|M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6|M10 11v6|M14 11v6|M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2",
  moon: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10z|M12 1v2|M12 21v2|M4.2 4.2l1.4 1.4|M18.4 18.4l1.4 1.4|M1 12h2|M21 12h2|M4.2 19.8l1.4-1.4|M18.4 5.6l1.4-1.4",
  logout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4|M16 17l5-5-5-5|M21 12H9",
  menu: "M3 12h18|M3 6h18|M3 18h18",
  x: "M18 6L6 18|M6 6l12 12",
  square: "M6 6h12v12H6z",
  shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
  plug: "M12 22v-5|M9 8V2|M15 8V2|M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8z",
  inbox: "M22 12h-6l-2 3h-4l-2-3H2|M5.5 5.1L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1z",
  upload: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4|M17 8l-5-5-5 5|M12 3v12",
  bot: "M12 8V4H8|M4 8h16v12H4z|M2 14h2|M20 14h2|M15 13v2|M9 13v2",
};
function icon(name, cls = "") {
  const el = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  el.setAttribute("viewBox", "0 0 24 24");
  el.setAttribute("class", ("icon " + cls).trim());
  el.setAttribute("aria-hidden", "true");
  for (const d of (ICONS[name] || "").split("|")) {
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
    p.setAttribute("d", d); el.append(p);
  }
  return el;
}
function hydrateIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => { if (!el.firstChild || el.dataset.icon && !el.querySelector("svg")) el.prepend(icon(el.dataset.icon)); });
}
function applyTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
}
function savedTheme() { try { return localStorage.getItem("ase_theme"); } catch { return null; } }
applyTheme(savedTheme());
const initials = (name, phone) => (name || "").trim().split(/\s+/).filter(Boolean).map((w) => w[0]).join("").slice(0, 2).toUpperCase()
  || (/\d{2}$/.test(phone || "") ? phone.slice(-2) : "?");

const svg = (tag, attrs = {}) => {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
};


async function api(path, opts = {}) {
  // Session cookie is HttpOnly; X-Requested-With is the CSRF guard the API requires on writes.
  const res = await fetch("/api/v1" + path, {
    ...opts,
    credentials: "same-origin",
    headers: { "X-Requested-With": "dashboard", "Content-Type": "application/json", ...(opts.headers || {}) },
  });
  if (res.status === 401 && path !== "/auth/login") { showLogin(); throw new Error("Сессия истекла"); }
  const body = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) throw new Error((body && (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail))) || res.statusText);
  return body;
}

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 3500);
}

const LEAD_LABEL = { HOT: "🔥 HOT", WARM: "WARM", COLD: "COLD", NOT_INTERESTED: "Не интересно" };
const STATUS_LABEL = { INITIATED: "Создан", RINGING: "Звонит", ANSWERED: "Идёт разговор", COMPLETED: "Завершён",
  NO_ANSWER: "Не ответил", BUSY: "Занято", VOICEMAIL: "Автоответчик", FAILED: "Ошибка" };
const REASON_LABEL = { "assistant-said-end-call-phrase": "AI завершил разговор", "assistant-ended-call": "AI завершил разговор",
  "customer-ended-call": "Клиент положил трубку", "customer-did-not-answer": "Не ответил", "customer-busy": "Занято",
  "voicemail": "Автоответчик", "silence-timed-out": "Тишина на линии", "exceeded-max-duration": "Превышена длительность" };
const MOOD_LABEL = { positive: "Позитивный", neutral: "Нейтральный", negative: "Негативный" };
const STAGE_LABEL = { NEW: "Новый", IN_PROGRESS: "В работе", MEETING: "Встреча", WON: "Сделка", LOST: "Отказ" };
const PURPOSE_LABEL = { OWN_USE: "Для себя", INVESTMENT: "Инвестиция", UNKNOWN: "—" };
const leadBadge = (s) => s ? h("span", { class: "badge " + s }, LEAD_LABEL[s] || s) : h("span", { class: "badge muted" }, "—");
const statusBadge = (s) => h("span", { class: "badge " + (s === "COMPLETED" ? "okb" : "muted") }, STATUS_LABEL[s] || s);
const pct = (v) => (v == null ? "—" : (v * 100).toFixed(1) + "%");
const usd = (v) => (v == null ? "—" : "$" + Number(v).toFixed(v < 1 ? 3 : 2));
const dur = (s) => (s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "0:00");
const dt = (v) => (v ? new Date(v).toLocaleString("ru-RU", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");

// ---------------------------------------------------------------- views
const views = {
  async overview(root) {
    const { summary: s, daily } = await api("/stats?days=14");
    root.append(
      h("div", { class: "head" }, h("div", {}, h("h1", {}, "Обзор"), h("small", {}, "Эффективность AI-менеджера по продажам")),
        h("div", { class: "actions" }, h("button", { class: "btn", onclick: openTestCall }, icon("phoneOut", "sm"), "Исходящий звонок"),
          h("button", { class: "btn primary", onclick: openWebCall }, icon("mic", "sm"), "Поговорить с AI"))),
      h("div", { class: "grid kpis" },
        kpi("Звонков", s.calls_total, `${s.total_minutes} мин разговоров`, "phone"),
        kpi("Дозвон", pct(s.contact_rate), `${s.answered} ответили`, "check", "ok"),
        kpi("Квалифицировано", pct(s.qualification_rate), `${s.qualified} HOT + WARM`, "target"),
        kpi("Горячие лиды", s.hot, `${pct(s.hot_ratio)} от ответивших`, "flame", "hot"),
        kpi("Цена звонка", usd(s.cost_per_call_usd), `всего ${usd(s.total_cost_usd)}`, "dollar"),
        kpi("Цена HOT-лида", usd(s.cost_per_hot_usd), `квалиф. лид ${usd(s.cost_per_qualified_usd)}`, "dollar"),
        kpi("Оценка AI", s.avg_ai_score ? `${s.avg_ai_score}/10` : "—", "качество разговоров", "star")),
      h("div", { class: "grid two" },
        h("div", { class: "card" }, h("h2", {}, "Звонки за 14 дней"), chart(daily)),
        h("div", { class: "card funnel" }, h("h2", {}, "Воронка"),
          funnelRow("Все звонки", s.calls_total, s.calls_total),
          funnelRow("Ответили", s.answered, s.calls_total),
          funnelRow("Актуально", s.relevant, s.calls_total),
          funnelRow("Квалифицированы", s.qualified, s.calls_total),
          funnelRow("Передано брокеру", s.manager_handoffs, s.calls_total))),
      h("div", { class: "card section" }, h("h2", {}, "Последние горячие лиды"), await recentHot()));
  },

  async calls(root) {
    const f = state.filters;
    const form = h("form", { class: "filters", onsubmit: (e) => { e.preventDefault(); state.callsOffset = 0; readFilters(form); route(); } },
      h("input", { name: "search", placeholder: "Телефон или имя", value: f.search || "" }),
      select("lead_status", f.lead_status, { "": "Все категории", HOT: "HOT", WARM: "WARM", COLD: "COLD", NOT_INTERESTED: "Не интересно" }),
      select("call_status", f.call_status, { "": "Все статусы", ...STATUS_LABEL }),
      select("direction", f.direction, { "": "Входящие и исходящие", INBOUND: "Входящие", OUTBOUND: "Исходящие" }),
      select("lead_stage", f.lead_stage, { "": "Все этапы", ...STAGE_LABEL }),
      h("button", { class: "btn" }, "Применить"),
      h("a", { class: "btn ghost", href: "/api/v1/calls/export.csv?" + new URLSearchParams(Object.fromEntries(Object.entries(f).filter(([k, v]) => v && ["lead_status", "lead_stage"].includes(k)))), download: "" }, icon("download", "sm"), "Экспорт CSV"));
    const qs = new URLSearchParams({ limit: 25, offset: state.callsOffset, ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)) });
    const data = await api("/calls?" + qs);
    root.append(h("div", { class: "head" }, h("h1", {}, "Звонки"), h("div", { class: "actions" },
      h("button", { class: "btn", onclick: openTestCall }, icon("phoneOut", "sm"), "Исходящий звонок"),
      h("button", { class: "btn primary", onclick: openWebCall }, icon("mic", "sm"), "Поговорить с AI"))),
      h("div", { class: "card" }, form, callsTable(data.items), pager(data)));
  },

  async contacts(root) {
    const search = state.contactSearch || "";
    const data = await api("/contacts?limit=200" + (search ? "&search=" + encodeURIComponent(search) : ""));
    const searchBox = h("input", { placeholder: "Поиск по имени или телефону", value: search, class: "grow-input",
      onkeydown: (e) => { if (e.key === "Enter") { state.contactSearch = e.target.value.trim(); route(); } } });
    root.append(
      h("div", { class: "head" },
        h("div", {}, h("h1", {}, "Контакты"), h("small", {}, `${data.total} в базе · можно загрузить выгрузку из любой CRM или Excel`)),
        h("div", { class: "actions" },
          h("button", { class: "btn", onclick: openAddContact }, icon("users", "sm"), "Добавить"),
          h("button", { class: "btn primary", onclick: openImportWizard }, icon("upload", "sm"), "Импорт базы"))),
      h("div", { class: "card" },
        h("div", { class: "filters" }, searchBox, h("button", { class: "btn", onclick: () => { state.contactSearch = searchBox.value.trim(); route(); } }, "Найти")),
        h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {}, h("th", {}, "Клиент"), h("th", {}, "Данные из CRM"), h("th", {}, "Добавлен"), h("th", {}, "Не звонить"), h("th", {}, ""))),
          h("tbody", {}, data.items.length ? data.items.map((c) => h("tr", { class: "static" },
            h("td", {}, h("div", { class: "client" }, h("span", { class: "avatar" }, initials(c.first_name, c.phone_number)),
              h("div", {}, h("b", {}, c.first_name || "Без имени"), h("small", {}, c.phone_number, c.crm_external_id ? ` · ID ${c.crm_external_id}` : "")))),
            h("td", {}, h("div", { class: "chips" }, Object.entries(c.attributes || {}).slice(0, 3).map(([k, v]) => h("span", { class: "chip", title: `${k}: ${v}` }, `${k}: ${String(v).slice(0, 24)}`)))),
            h("td", { class: "when" }, dt(c.created_at)),
            h("td", {}, h("label", { class: "switch" }, h("input", { type: "checkbox", checked: c.do_not_call, onchange: (e) => toggleDnc(c.id, e.target.checked) }), h("span", {}))),
            h("td", {}, h("button", { class: "btn ghost small icon-only", title: "Удалить все данные клиента", "aria-label": "Удалить", onclick: () => eraseContact(c) }, icon("trash", "sm"))))) :
            h("tr", { class: "static" }, h("td", { colspan: 5, class: "empty" }, icon("users"), h("div", {}, search ? "Ничего не найдено" : "База пуста — загрузите выгрузку из CRM или Excel"),
              search ? null : h("button", { class: "btn primary", style: "margin-top:12px", onclick: openImportWizard }, icon("upload", "sm"), "Импорт базы"))))))));
  },

  async campaigns(root) {
    const list = await api("/campaigns");
    const sum = (f) => list.reduce((a, c) => a + (f(c) || 0), 0);
    root.append(...[
      h("div", { class: "head" },
        h("div", {}, h("h1", {}, "Кампании"), h("small", {}, "Обзвон базы: реактивация, новые лиды, пропущенные звонки и перезвоны AI")),
        h("button", { class: "btn primary", onclick: () => openCampaignWizard() }, icon("rocket", "sm"), "Новая кампания")),
      list.length ? h("div", { class: "grid kpis" },
        kpi("Активные", list.filter((c) => c.status === "RUNNING").length, `из ${list.length} кампаний`, "rocket"),
        kpi("В очереди", sum((c) => c.progress.QUEUED), "ждут звонка", "clock"),
        kpi("Обработано", sum((c) => c.progress.completed), `из ${sum((c) => c.progress.total)} контактов`, "check", "ok"),
        kpi("HOT-лиды", sum((c) => c.stats.hot), `потрачено ${usd(sum((c) => c.stats.total_cost_usd))}`, "flame", "hot")) : null,
      list.length ? h("div", { class: "campaign-grid section" }, list.map(campaignCard)) :
        h("div", { class: "card section empty" }, icon("rocket"), h("div", {}, h("b", {}, "Кампаний пока нет")),
          h("small", {}, "Загрузите базу контактов и запустите обзвон — AI сам позвонит каждому в рабочее время"),
          h("button", { class: "btn primary", style: "margin-top:14px", onclick: () => openCampaignWizard() }, icon("rocket", "sm"), "Создать кампанию"))].filter(Boolean));
  },

  async settings(root) {
    const me = await api("/me");
    const item = (label, ok, hint, ic) => h("div", { class: "status-item" },
      h("div", { class: "si" }, h("span", { class: "kpi-ic" }, icon(ic, "sm")), h("div", {}, h("b", {}, label), h("small", {}, hint))),
      h("span", { class: "badge " + (ok ? "okb" : "HOT") }, ok ? "Подключено" : "Не подключено"));
    root.append(h("div", { class: "head" }, h("h1", {}, "Подключения")),
      h("div", { class: "card status-list" },
        item("Входящие звонки", me.inbound_ready, "AI-менеджер принимает звонки на номер агентства", "phone"),
        item("Исходящие звонки", me.outbound_ready, "Кампании обзвона, перезвоны и тестовые звонки", "phoneOut"),
        item("Telegram-уведомления", me.telegram_connected, "HOT-лиды, перезвоны и ежедневный отчёт менеджерам", "send"),
        item("CRM", me.crm_connected, "Подписанные webhook-события после каждого звонка", "plug"),
        h("small", {}, `Одновременных звонков: до ${me.max_concurrent_calls}. Tenant: ${me.slug}`)),
      passwordCard());
  },
};

function passwordCard() {
  const form = h("form", { class: "form-row", onsubmit: async (e) => {
    e.preventDefault();
    const fd = Object.fromEntries(new FormData(form).entries());
    if (fd.new_password !== fd.repeat) return toast("Пароли не совпадают");
    try {
      await api("/auth/change-password", { method: "POST", body: JSON.stringify({ current_password: fd.current_password, new_password: fd.new_password }) });
      form.reset(); toast("Пароль изменён. Другие устройства вышли из аккаунта.");
    } catch (err) {
      toast(/wrong/.test(err.message) ? "Текущий пароль неверный" : /at least|mix/.test(err.message) ? "Пароль: от 10 символов, буквы и цифры" : "Ошибка: " + err.message);
    }
  } },
    h("label", {}, "Текущий пароль", h("input", { name: "current_password", type: "password", autocomplete: "current-password", required: true })),
    h("label", {}, "Новый пароль", h("input", { name: "new_password", type: "password", autocomplete: "new-password", minlength: 10, required: true })),
    h("label", {}, "Повторите", h("input", { name: "repeat", type: "password", autocomplete: "new-password", minlength: 10, required: true })),
    h("label", {}, "\u00a0", h("button", { class: "btn primary" }, "Сменить пароль")));
  return h("div", { class: "card section" }, h("h2", {}, "Безопасность"), form);
}

function kpi(label, value, sub, ic = "chart", tone = "") {
  return h("div", { class: "card kpi " + tone },
    h("div", { class: "kpi-top" }, h("span", {}, label), h("span", { class: "kpi-ic" }, icon(ic, "sm"))),
    h("div", { class: "v" }, value ?? "—"), h("div", { class: "s" }, sub));
}
function funnelRow(label, v, total) {
  const w = total ? Math.round((v / total) * 100) : 0;
  return h("div", { class: "row" }, h("span", {}, label), h("div", { class: "bar" }, h("i", { style: `width:${w}%` })), h("b", {}, v));
}
function select(name, value, options) {
  return h("select", { name }, Object.entries(options).map(([v, l]) => h("option", { value: v, selected: v === (value || "") }, l)));
}
function readFilters(form) { state.filters = Object.fromEntries(new FormData(form).entries()); }

function chart(series) {
  const W = 600, H = 190, P = 24, DAYS = 14;
  const byDay = Object.fromEntries(series.map((d) => [d.day, d]));
  const daily = [];
  for (let i = DAYS - 1; i >= 0; i--) {
    const d = new Date(Date.now() - i * 864e5);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    daily.push(byDay[key] || { day: key, calls: 0, answered: 0, hot: 0 });
  }
  const el = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "Звонки по дням" });
  const max = Math.max(1, ...daily.map((d) => d.calls));
  const bw = (W - P * 2) / DAYS, sc = (H - P * 2) / max;
  el.append(svg("line", { x1: P, x2: W - P, y1: H - P, y2: H - P, stroke: "currentColor", opacity: 0.15 }));
  daily.forEach((d, i) => {
    const x = P + i * bw + bw * 0.2, w = bw * 0.6;
    const bar = (v, fill, op = 1) => v && el.append(svg("rect", { x, y: H - P - v * sc, width: w, height: v * sc, rx: 3, fill, opacity: op }));
    bar(d.calls, "currentColor", 0.18); bar(d.answered, "#4f46e5"); bar(d.hot, "#dc2626");
    if (d.calls) { const v = svg("text", { x: x + w / 2, y: H - P - d.calls * sc - 4, "text-anchor": "middle" }); v.textContent = d.calls; el.append(v); }
    if (i % 2 === 0 || i === DAYS - 1) { const t = svg("text", { x: x + w / 2, y: H - 6, "text-anchor": "middle" }); t.textContent = d.day.slice(8) + "." + d.day.slice(5, 7); el.append(t); }
  });
  const legend = h("div", { class: "legend" }, h("span", {}, h("i", { class: "lg all" }), "Все"), h("span", {}, h("i", { class: "lg ans" }), "Ответили"), h("span", {}, h("i", { class: "lg hot" }), "HOT"));
  return h("div", {}, el, legend);
}

async function recentHot() {
  const data = await api("/calls?lead_status=HOT&limit=5");
  return data.items.length ? callsTable(data.items, true) : h("div", { class: "empty" }, icon("flame"), h("div", {}, "Горячих лидов пока нет"));
}

function callsTable(items, compact = false) {
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Время"), h("th", {}, "Клиент"), h("th", {}, "Статус"), h("th", {}, "Длит."),
      h("th", {}, "Лид"), compact ? null : h("th", {}, "Район / бюджет"), h("th", {}, "Резюме"), compact ? null : h("th", {}, "Действия"))),
    h("tbody", {}, items.length ? items.map((c) => h("tr", { onclick: () => openCall(c.id) },
      h("td", { class: "when" }, dt(c.created_at), h("small", {}, c.direction === "INBOUND" ? "входящий" : "исходящий")),
      h("td", {}, h("div", { class: "client" }, h("span", { class: "avatar" }, initials(c.first_name, c.phone_number)),
        h("div", {}, h("b", {}, c.first_name || "Без имени"), h("small", {}, c.phone_number)))),
      h("td", {}, statusBadge(c.call_status)),
      h("td", {}, dur(c.duration_seconds)),
      h("td", {}, leadBadge(c.lead_status)),
      compact ? null : h("td", {}, c.target_region || "—", h("small", {}, c.budget || "")),
      h("td", { class: "summary" }, (c.ai_summary || "—").slice(0, 110) + ((c.ai_summary || "").length > 110 ? "…" : "")),
      compact ? null : h("td", {}, c.lead_stage ? h("span", { class: "badge stage-" + c.lead_stage }, STAGE_LABEL[c.lead_stage]) : null, " ",
        c.manager_handoff_needed ? h("span", { class: "badge HOT" }, "Брокеру") : null,
        c.follow_up_needed ? h("span", { class: "badge WARM" }, "Follow-up") : null))) :
      h("tr", {}, h("td", { colspan: 8, class: "empty" }, icon("inbox"), h("div", {}, "Звонков пока нет — нажмите «Поговорить с AI»"))))));
}

function pager(data) {
  const from = data.total ? data.offset + 1 : 0, to = data.offset + data.items.length;
  const go = (d) => { state.callsOffset = Math.max(0, state.callsOffset + d); route(); };
  return h("div", { class: "pager" }, h("span", {}, `${from}–${to} из ${data.total}`),
    h("div", {}, h("button", { class: "btn small", disabled: data.offset === 0, onclick: () => go(-data.limit) }, "←"), " ",
      h("button", { class: "btn small", disabled: to >= data.total, onclick: () => go(data.limit) }, "→")));
}

async function openCall(id) {
  const c = await api("/calls/" + id);
  const fact = (label, v) => h("div", { class: "fact" }, h("small", {}, label), h("b", {}, v ?? "—"));
  const safeAudio = c.recording_url || c.is_answered ? h("audio", { controls: true, preload: "none", src: `/api/v1/calls/${encodeURIComponent(c.id)}/recording` }) : null;
  openDrawer(h("div", {},
    h("div", { class: "call-head" },
      h("span", { class: "avatar lg" }, initials(c.first_name, c.phone_number)),
      h("div", { class: "grow" }, h("h1", {}, c.first_name || "Без имени"),
        h("small", {}, `${c.phone_number} · ${dt(c.created_at)} · ${c.direction === "INBOUND" ? "входящий" : "исходящий"}`)),
      c.ai_score ? h("div", { class: "score", title: "Оценка AI-разговора", style: `--p:${c.ai_score * 10};--sc:${c.ai_score >= 8 ? "#10b981" : c.ai_score >= 5 ? "#f59e0b" : "#ef4444"}` }, h("span", {}, c.ai_score)) : null,
      leadBadge(c.lead_status)),
    safeAudio,
    h("div", { class: "facts" },
      fact("Статус", STATUS_LABEL[c.call_status] || c.call_status), fact("Длительность", dur(c.duration_seconds)),
      fact("Район", c.target_region), fact("Бюджет", c.budget),
      fact("Что ищет", c.property_type), fact("Сроки", c.timeline),
      fact("Цель", PURPOSE_LABEL[c.purpose] || c.purpose), fact("Актуально", c.is_relevant == null ? "—" : c.is_relevant ? "Да" : "Нет"),
      fact("Передать брокеру", c.manager_handoff_needed ? "Да" : "Нет"), fact("Follow-up", c.follow_up_needed ? c.follow_up_reason || "Да" : "Нет"),
      fact("Стоимость", usd(c.cost_usd)), fact("Причина завершения", REASON_LABEL[c.ended_reason] || c.ended_reason)),
    c.next_step ? h("div", { class: "callout section" }, h("small", {}, "Следующий шаг"), h("b", {}, c.next_step)) : null,
    (c.customer_mood || (c.objections || []).length) ? h("div", { class: "section" }, h("h2", {}, "Настроение и возражения"),
      h("div", { class: "chips" },
        c.customer_mood ? h("span", { class: "badge mood-" + c.customer_mood }, MOOD_LABEL[c.customer_mood] || c.customer_mood) : null,
        (c.objections || []).map((o) => h("span", { class: "chip" }, o)))) : null,
    c.lead_status ? leadEditor(c) : null,
    h("div", { class: "section" }, h("h2", {}, "AI-резюме"), h("p", {}, c.ai_summary || "—")),
    (c.agent_actions || []).length ? h("div", { class: "section" }, h("h2", {}, "Действия AI во время звонка"),
      c.agent_actions.map((a) => h("div", { class: "fact" },
        h("small", {}, dt(a.at)),
        h("b", {}, a.type === "notify_manager_now" ? "🔴 Уведомил менеджера в Telegram" : "📅 Записал перезвон: " + (a.when || "")),
        a.customer_request || a.reason || a.note || ""))) : null,
    h("div", { class: "section" }, h("h2", {}, "Транскрипт"), h("div", { class: "chat" },
      (c.transcript || []).length ? c.transcript.map((m) => h("div", { class: "msg " + m.role }, h("small", {}, m.role === "assistant" ? "AI" : "Клиент"), m.text)) :
        h("div", { class: "empty" }, "Транскрипта нет")))));
}

function leadEditor(c) {
  const stage = select("stage", c.lead_stage || "NEW", STAGE_LABEL);
  const note = h("textarea", { rows: 2, maxlength: 2000, placeholder: "Комментарий менеджера: договорённости, следующий шаг…" }, c.manager_note || "");
  const save = h("button", { class: "btn primary small", onclick: async () => {
    try {
      await api(`/calls/${c.id}/lead`, { method: "PATCH", body: JSON.stringify({ stage: stage.value, note: note.value }) });
      toast("Сохранено ✅");
    } catch (e) { toast("Ошибка: " + e.message); }
  } }, "Сохранить");
  return h("div", { class: "section card lead-editor" }, h("h2", {}, "Работа с лидом"), h("div", { class: "form-row" }, stage, save), note);
}

function openTestCall() {
  const form = h("form", { onsubmit: async (e) => {
    e.preventDefault();
    const fd = Object.fromEntries(new FormData(form).entries());
    try {
      const r = await api("/calls/trigger", { method: "POST", body: JSON.stringify({ phone_number: fd.phone, first_name: fd.name || null }) });
      toast("Звонок запущен ✅"); closeDrawer(); location.hash = "#calls"; route();
      setTimeout(() => openCall(r.call_session_id), 400);
    } catch (err) { toast("Ошибка: " + err.message); }
  } },
    h("h1", {}, "Тестовый звонок"),
    h("p", {}, h("small", {}, state.me && !state.me.outbound_ready ? "⚠️ Исходящие звонки не настроены — используйте входящий: позвоните на номер агентства." : "AI позвонит на указанный номер.")),
    h("div", { class: "form-row" }, h("label", {}, "Телефон", h("input", { name: "phone", required: true, placeholder: "+998901234567" })),
      h("label", {}, "Имя", h("input", { name: "name", placeholder: "Алишер" }))),
    h("button", { class: "btn primary", disabled: state.me && !state.me.outbound_ready }, "Позвонить"));
  openDrawer(form);
}





async function eraseContact(c) {
  if (!confirm(`Удалить ${c.phone_number} и ВСЕ его звонки, записи и данные? Это необратимо.`)) return;
  try { await api("/contacts/" + c.id, { method: "DELETE" }); toast("Данные клиента удалены"); route(); }
  catch (e) { toast(e.message.includes("owner") ? "Удалять может только владелец аккаунта" : "Ошибка: " + e.message); }
}

async function toggleDnc(id, value) {
  try { await api("/contacts/" + id, { method: "PATCH", body: JSON.stringify({ do_not_call: value }) }); toast(value ? "Больше не звоним" : "Звонки разрешены"); }
  catch (e) { toast(e.message); }
}

function openDrawer(content) { const b = $("#drawer-body"); b.replaceChildren(content); $("#drawer").hidden = false; }
function closeDrawer() { if (activeCall) activeCall.stop(); $("#drawer").hidden = true; }


// ---------------------------------------------------------------- campaigns
const CAMPAIGN_TYPES = {
  REACTIVATION: ["Реактивация базы", "Старые заявки: актуален ли ещё запрос"],
  NEW_LEADS: ["Новые лиды", "Быстрый звонок по свежим заявкам"],
  MISSED_CALL: ["Пропущенные звонки", "Перезвон тем, кто не дозвонился"],
  FOLLOW_UP: ["Перезвоны (AI)", "AI перезванивает в согласованное время"],
};
const CAMPAIGN_STATUS = { DRAFT: ["Черновик", "muted"], RUNNING: ["Идёт обзвон", "okb"], PAUSED: ["Пауза", "WARM"], COMPLETED: ["Завершена", "COLD"] };
const QUEUE_STATUS = { QUEUED: ["В очереди", "muted"], IN_PROGRESS: ["Звоним", "COLD"], DONE: ["Готово", "okb"], FAILED: ["Ошибка", "HOT"], SKIPPED: ["Пропущен", "muted"] };
const hm = (t) => (t || "").slice(0, 5);

function statusPill(map, key) { const [label, cls] = map[key] || [key, "muted"]; return h("span", { class: "badge " + cls }, h("i", { class: "dot" }), label); }

function progressBar(p) {
  const t = p.total || 1;
  const seg = (k, cls) => (p[k] ? h("i", { class: cls, style: `width:${(p[k] / t) * 100}%`, title: `${QUEUE_STATUS[k][0]}: ${p[k]}` }) : null);
  return h("div", { class: "progress" }, seg("DONE", "seg-done"), seg("IN_PROGRESS", "seg-run"), seg("FAILED", "seg-fail"), seg("SKIPPED", "seg-skip"));
}

async function campaignAction(c, action) {
  try { await api(`/campaigns/${c.id}/${action}`, { method: "POST" }); toast(action === "start" ? "Кампания запущена — AI начнёт звонить в рабочее окно" : "Кампания на паузе"); route(); }
  catch (e) { toast(/not configured/.test(e.message) ? "Исходящие звонки не настроены — подключите номер" : e.message); }
}

function campaignCard(c) {
  const p = c.progress, s = c.stats || {};
  const [typeLabel] = CAMPAIGN_TYPES[c.type] || [c.type];
  const metric = (label, value) => h("div", { class: "metric" }, h("small", {}, label), h("b", {}, value));
  return h("div", { class: "card campaign-card" },
    h("div", { class: "cc-head" },
      h("div", { class: "grow" }, h("small", {}, typeLabel), h("h2", {}, c.title)),
      statusPill(CAMPAIGN_STATUS, c.status)),
    h("div", { class: "cc-meta" }, icon("clock", "sm"), `${hm(c.call_window_start)}–${hm(c.call_window_end)} · ${c.max_attempts} попыт. · пауза ${c.retry_delay_minutes} мин`),
    progressBar(p),
    h("small", {}, `Обработано ${p.completed || 0} из ${p.total || 0}`),
    h("div", { class: "metrics" },
      metric("В очереди", p.QUEUED || 0), metric("Дозвон", pct(s.contact_rate)), metric("HOT", s.hot || 0), metric("Расходы", usd(s.total_cost_usd))),
    h("div", { class: "cc-actions" },
      c.status === "RUNNING"
        ? h("button", { class: "btn small", onclick: () => campaignAction(c, "pause") }, "Пауза")
        : h("button", { class: "btn small primary", onclick: () => campaignAction(c, "start") }, c.status === "COMPLETED" ? "Возобновить" : "Запустить"),
      h("button", { class: "btn small ghost", onclick: () => openCampaign(c.id) }, "Подробнее →")));
}

function openCampaignWizard() {
  const form = h("form", { class: "wizard", onsubmit: async (e) => {
    e.preventDefault();
    const fd = Object.fromEntries(new FormData(form).entries());
    const btn = form.querySelector("button[type=submit]"); btn.disabled = true;
    try {
      const c = await api("/campaigns", { method: "POST", body: JSON.stringify({
        title: fd.title, type: fd.type, call_window_start: fd.start, call_window_end: fd.end,
        max_attempts: +fd.attempts, retry_delay_minutes: +fd.delay }) });
      let added = 0;
      if (fd.audience !== "none") added = (await api(`/campaigns/${c.id}/contacts`, { method: "POST", body: JSON.stringify({ audience: fd.audience }) })).enqueued;
      if (fd.autostart && added) await api(`/campaigns/${c.id}/start`, { method: "POST" }).catch((err) => toast(err.message));
      toast(`Кампания создана · в очереди ${added}`); closeDrawer(); route();
    } catch (err) { toast("Ошибка: " + err.message); btn.disabled = false; }
  } },
    h("h1", {}, "Новая кампания"),
    h("small", {}, "AI позвонит каждому контакту в рабочее окно, повторит попытку, если не ответили, и передаст горячих брокерам."),
    h("label", {}, "Название", h("input", { name: "title", required: true, maxlength: 255, value: "Реактивация базы " + new Date().toLocaleDateString("ru-RU") })),
    h("div", { class: "field" }, h("span", { class: "flabel" }, "Тип"),
      h("div", { class: "choice-grid" }, Object.entries(CAMPAIGN_TYPES).filter(([k]) => k !== "FOLLOW_UP").map(([k, [title, desc]], i) =>
        h("label", { class: "choice" }, h("input", { type: "radio", name: "type", value: k, checked: i === 0 }), h("b", {}, title), h("small", {}, desc))))),
    h("div", { class: "form-row" },
      h("label", {}, "Звонить с", h("input", { name: "start", type: "time", value: "10:00", required: true })),
      h("label", {}, "до", h("input", { name: "end", type: "time", value: "20:00", required: true })),
      h("label", {}, "Попыток", select("attempts", "2", { 1: "1", 2: "2", 3: "3", 4: "4", 5: "5" })),
      h("label", {}, "Пауза между", select("delay", "120", { 30: "30 мин", 60: "1 час", 120: "2 часа", 240: "4 часа", 1440: "1 день" }))),
    h("div", { class: "field" }, h("span", { class: "flabel" }, "Кого обзвонить"),
      h("div", { class: "choice-grid" },
        [["never_called", "Ещё не звонили", "Контакты без единого звонка"], ["all", "Вся база", "Все, кроме «не звонить»"], ["none", "Выберу позже", "Добавлю при импорте файла"]].map(([v, t, d], i) =>
          h("label", { class: "choice" }, h("input", { type: "radio", name: "audience", value: v, checked: i === 0 }), h("b", {}, t), h("small", {}, d))))),
    h("label", { class: "check" }, h("input", { type: "checkbox", name: "autostart", value: "1", checked: true }), "Запустить сразу после создания"),
    h("button", { class: "btn primary", type: "submit" }, icon("rocket", "sm"), "Создать кампанию"));
  openDrawer(form);
}

async function openCampaign(id, statusFilter = "") {
  const c = await api(`/campaigns/${id}`);
  const q = await api(`/campaigns/${id}/contacts?limit=100` + (statusFilter ? `&status=${statusFilter}` : ""));
  const s = c.stats || {}, p = c.progress;
  const tabs = [["", "Все", p.total], ["QUEUED", "В очереди", p.QUEUED], ["IN_PROGRESS", "Звоним", p.IN_PROGRESS], ["DONE", "Готово", p.DONE], ["FAILED", "Ошибки", p.FAILED], ["SKIPPED", "Пропущены", p.SKIPPED]];
  const edit = h("form", { class: "form-row", onsubmit: async (e) => {
    e.preventDefault();
    const fd = Object.fromEntries(new FormData(edit).entries());
    try { await api(`/campaigns/${id}`, { method: "PATCH", body: JSON.stringify({ call_window_start: fd.start, call_window_end: fd.end, max_attempts: +fd.attempts, retry_delay_minutes: +fd.delay }) }); toast("Настройки сохранены"); openCampaign(id, statusFilter); }
    catch (err) { toast("Ошибка: " + err.message); }
  } },
    h("label", {}, "С", h("input", { name: "start", type: "time", value: hm(c.call_window_start) })),
    h("label", {}, "До", h("input", { name: "end", type: "time", value: hm(c.call_window_end) })),
    h("label", {}, "Попыток", select("attempts", String(c.max_attempts), { 1: "1", 2: "2", 3: "3", 4: "4", 5: "5" })),
    h("label", {}, "Пауза, мин", h("input", { name: "delay", type: "number", min: 5, value: c.retry_delay_minutes })),
    h("label", {}, "\u00a0", h("button", { class: "btn" }, "Сохранить")));
  openDrawer(h("div", {},
    h("div", { class: "call-head" }, h("span", { class: "kpi-ic big" }, icon("rocket")),
      h("div", { class: "grow" }, h("h1", {}, c.title), h("small", {}, (CAMPAIGN_TYPES[c.type] || [c.type])[0])), statusPill(CAMPAIGN_STATUS, c.status)),
    h("div", { class: "actions" },
      c.status === "RUNNING" ? h("button", { class: "btn", onclick: async () => { await campaignAction(c, "pause"); openCampaign(id); } }, "Пауза")
        : h("button", { class: "btn primary", onclick: async () => { await campaignAction(c, "start"); openCampaign(id); } }, "Запустить"),
      h("button", { class: "btn", onclick: async () => { const r = await api(`/campaigns/${id}/contacts`, { method: "POST", body: JSON.stringify({ audience: "never_called" }) }); toast(`Добавлено ${r.enqueued}`); openCampaign(id); } }, "Добавить новых из базы"),
      h("button", { class: "btn ghost", onclick: () => openImportWizard(id) }, icon("upload", "sm"), "Загрузить файл")),
    h("div", { class: "facts" },
      h("div", { class: "fact" }, h("small", {}, "Звонков"), h("b", {}, s.calls_total ?? 0)),
      h("div", { class: "fact" }, h("small", {}, "Дозвон"), h("b", {}, pct(s.contact_rate))),
      h("div", { class: "fact" }, h("small", {}, "HOT / WARM"), h("b", {}, `${s.hot || 0} / ${s.warm || 0}`)),
      h("div", { class: "fact" }, h("small", {}, "Цена HOT-лида"), h("b", {}, usd(s.cost_per_hot_usd)))),
    progressBar(p), h("small", {}, `Обработано ${p.completed || 0} из ${p.total || 0}`),
    h("div", { class: "section" }, h("h2", {}, "Расписание"), edit),
    h("div", { class: "section" }, h("h2", {}, "Очередь"),
      h("div", { class: "tabs" }, tabs.map(([k, label, n]) => h("button", { class: "tab" + (k === statusFilter ? " active" : ""), onclick: () => openCampaign(id, k) }, label, h("span", {}, n || 0)))),
      h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, "Клиент"), h("th", {}, "Статус"), h("th", {}, "Попыток"), h("th", {}, "Результат"), h("th", {}, "След. попытка"))),
        h("tbody", {}, q.items.length ? q.items.map((i) => h("tr", { class: i.last_call_session_id ? "" : "static", onclick: () => i.last_call_session_id && openCall(i.last_call_session_id) },
          h("td", {}, h("b", {}, i.first_name || "Без имени"), h("small", {}, i.phone_number)),
          h("td", {}, statusPill(QUEUE_STATUS, i.status)),
          h("td", {}, i.attempts),
          h("td", {}, LEAD_LABEL[i.last_outcome] ? leadBadge(i.last_outcome) : (STATUS_LABEL[i.last_outcome] || i.last_outcome || "—")),
          h("td", { class: "when" }, i.status === "QUEUED" ? dt(i.next_attempt_at) : "—"))) :
          h("tr", { class: "static" }, h("td", { colspan: 5, class: "empty" }, "Здесь пока пусто"))))))));
}

// ---------------------------------------------------------------- contacts
const ROLE_LABEL = { phone: "Телефон", first_name: "Имя", last_name: "Фамилия", full_name: "ФИО (имя и фамилия)", crm_external_id: "ID в CRM", attribute: "Доп. поле (видит AI)", ignore: "Не загружать" };

function openAddContact() {
  const form = h("form", { class: "wizard", onsubmit: async (e) => {
    e.preventDefault();
    const fd = Object.fromEntries(new FormData(form).entries());
    try {
      await api("/contacts", { method: "POST", body: JSON.stringify({ phone_number: fd.phone, first_name: fd.name || null, attributes: fd.note ? { "Комментарий": fd.note } : null }) });
      toast("Контакт добавлен"); closeDrawer(); route();
    } catch (err) { toast(/E\.164|format/.test(err.message) ? "Неверный номер телефона" : "Ошибка: " + err.message); }
  } },
    h("h1", {}, "Новый контакт"),
    h("label", {}, "Телефон", h("input", { name: "phone", required: true, placeholder: "90 123 45 67 или +998901234567" })),
    h("label", {}, "Имя и фамилия", h("input", { name: "name", maxlength: 100 })),
    h("label", {}, "Комментарий для AI", h("textarea", { name: "note", rows: 3, maxlength: 500, placeholder: "Например: интересовался 2-комнатной в Чиланзаре" })),
    h("button", { class: "btn primary", type: "submit" }, "Сохранить"));
  openDrawer(form);
}

async function apiUpload(path, file) {
  const fd = new FormData(); fd.append("file", file);
  const res = await fetch("/api/v1" + path, { method: "POST", body: fd, credentials: "same-origin", headers: { "X-Requested-With": "dashboard" } });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error((body && body.detail) || res.statusText);
  return body;
}

function openImportWizard(campaignId = null) {
  const input = h("input", { type: "file", accept: ".xlsx,.xlsm,.csv,.txt,text/csv", hidden: true });
  const drop = h("div", { class: "dropzone", onclick: () => input.click() },
    icon("upload", "lg"), h("b", {}, "Перетащите файл сюда или нажмите, чтобы выбрать"),
    h("small", {}, "Excel (.xlsx) или CSV из любой CRM: AmoCRM, Bitrix24, 1С, Google Sheets. До 5 МБ, до 5000 строк."));
  const status = h("div", { class: "muted-text" });
  const handle = async (file) => {
    if (!file) return;
    status.textContent = "Читаю файл…";
    try { showMapping(await apiUpload("/contacts/parse", file), file.name, campaignId); }
    catch (e) { status.textContent = ""; toast(e.message); }
  };
  input.addEventListener("change", () => handle(input.files[0]));
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); handle(e.dataTransfer.files[0]); });
  openDrawer(h("div", { class: "wizard" }, h("div", { class: "steps" }, h("span", { class: "on" }, "1 Файл"), h("span", {}, "2 Колонки"), h("span", {}, "3 Загрузка")),
    h("h1", {}, "Импорт базы контактов"), drop, input, status));
}

const looksLikePhone = (v) => (v || "").replace(/\D/g, "").length >= 9;

async function showMapping(parsed, filename, campaignId) {
  const campaigns = await api("/campaigns").catch(() => []);
  const mapping = [...parsed.mapping];
  const summary = h("div", { class: "callout" });
  const recount = () => {
    const pi = mapping.indexOf("phone");
    const ok = pi < 0 ? 0 : parsed.rows.filter((r) => looksLikePhone(r[pi])).length;
    summary.replaceChildren(
      h("b", {}, pi < 0 ? "Выберите колонку с телефоном" : `Готово к загрузке: ${ok} из ${parsed.total_rows}`),
      h("small", {}, pi < 0 ? "Без телефона контакт не загрузить." : `${parsed.total_rows - ok} строк без корректного номера будут пропущены.` + (parsed.truncated ? " Файл обрезан до 5000 строк." : "")));
    go.disabled = pi < 0;
  };
  const cols = parsed.columns.map((col, i) => {
    const sel = h("select", { onchange: (e) => {
      const role = e.target.value;
      if (["phone", "first_name", "last_name", "full_name", "crm_external_id"].includes(role)) mapping.forEach((r, j) => { if (r === role && j !== i) { mapping[j] = "attribute"; table.querySelectorAll("select")[j].value = "attribute"; } });
      mapping[i] = role; recount();
    } }, parsed.roles.map((r) => h("option", { value: r, selected: r === mapping[i] }, ROLE_LABEL[r])));
    return { col, sel, samples: parsed.rows.slice(0, 3).map((r) => r[i]).filter(Boolean) };
  });
  const table = h("div", { class: "mapping" }, cols.map(({ col, sel, samples }) =>
    h("div", { class: "map-row" }, h("div", {}, h("b", {}, col), h("small", {}, samples.join(" · ").slice(0, 80) || "пусто")), sel)));
  const campSel = select("campaign", campaignId || "", { "": "Не добавлять в кампанию", ...Object.fromEntries(campaigns.filter((c) => c.type !== "FOLLOW_UP").map((c) => [c.id, c.title])) });
  const go = h("button", { class: "btn primary", onclick: () => runImport(parsed, mapping, campSel.value) }, icon("upload", "sm"), "Загрузить контакты");
  openDrawer(h("div", { class: "wizard" }, h("div", { class: "steps" }, h("span", { class: "done" }, "1 Файл"), h("span", { class: "on" }, "2 Колонки"), h("span", {}, "3 Загрузка")),
    h("h1", {}, "Что в каких колонках?"),
    h("small", {}, `${filename} · ${parsed.format.toUpperCase()}${parsed.encoding ? " · " + parsed.encoding : ""} · ${parsed.total_rows} строк. Мы угадали колонки — проверьте.`),
    table, h("label", {}, "Добавить в кампанию", campSel), summary, go));
  recount();
}

async function runImport(parsed, mapping, campaignId) {
  const idx = (role) => mapping.indexOf(role);
  const val = (row, role) => (idx(role) >= 0 ? (row[idx(role)] || "").trim() : "");
  const contacts = parsed.rows.map((row) => {
    const name = val(row, "full_name") || [val(row, "first_name"), val(row, "last_name")].filter(Boolean).join(" ");
    const attributes = {};
    mapping.forEach((r, i) => { if (r === "attribute" && row[i]) attributes[parsed.columns[i]] = row[i]; });
    return { phone_number: val(row, "phone"), first_name: name.slice(0, 100) || null, crm_external_id: val(row, "crm_external_id").slice(0, 100) || null, attributes };
  }).filter((c) => c.phone_number);
  const bar = h("i", { class: "seg-done", style: "width:0%" });
  const label = h("b", {}, "Загружаю…");
  openDrawer(h("div", { class: "wizard" }, h("div", { class: "steps" }, h("span", { class: "done" }, "1 Файл"), h("span", { class: "done" }, "2 Колонки"), h("span", { class: "on" }, "3 Загрузка")),
    h("h1", {}, "Загрузка"), h("div", { class: "progress big" }, bar), label));
  let upserted = 0, enqueued = 0; const invalid = [];
  for (let i = 0; i < contacts.length; i += 1000) {
    const chunk = contacts.slice(i, i + 1000);
    try {
      const r = await api("/contacts/import", { method: "POST", body: JSON.stringify({ contacts: chunk, campaign_id: campaignId || null }) });
      upserted += r.upserted; enqueued += r.enqueued; invalid.push(...r.invalid.map((x) => ({ ...x, index: x.index + i })));
    } catch (e) { toast("Ошибка: " + e.message); break; }
    bar.style.width = Math.round(((i + chunk.length) / contacts.length) * 100) + "%";
  }
  const skipped = parsed.total_rows - contacts.length;
  label.replaceChildren();
  openDrawer(h("div", { class: "wizard" }, h("div", { class: "steps" }, h("span", { class: "done" }, "1 Файл"), h("span", { class: "done" }, "2 Колонки"), h("span", { class: "done" }, "3 Загрузка")),
    h("div", { class: "result-ok" }, icon("check", "lg")), h("h1", {}, "База загружена"),
    h("div", { class: "facts" },
      h("div", { class: "fact" }, h("small", {}, "Загружено / обновлено"), h("b", {}, upserted)),
      h("div", { class: "fact" }, h("small", {}, "Добавлено в кампанию"), h("b", {}, enqueued)),
      h("div", { class: "fact" }, h("small", {}, "Неверный номер"), h("b", {}, invalid.length)),
      h("div", { class: "fact" }, h("small", {}, "Без телефона"), h("b", {}, skipped))),
    invalid.length ? h("div", { class: "section" }, h("h2", {}, "Строки с ошибкой"), h("div", { class: "chips" }, invalid.slice(0, 20).map((x) => h("span", { class: "chip" }, `${x.phone_number || "—"}`)))) : null,
    h("div", { class: "actions" }, h("button", { class: "btn primary", onclick: () => { closeDrawer(); location.hash = "#contacts"; route(); } }, "К контактам"),
      campaignId ? h("button", { class: "btn", onclick: () => openCampaign(campaignId) }, "К кампании") : null)));
}

// ---------------------------------------------------------------- browser call (Vapi Web SDK)
const VAPI_SDK = "https://cdn.jsdelivr.net/npm/@vapi-ai/web@2.7.1/+esm";
let activeCall = null;

async function openWebCall() {
  const status = h("div", { class: "wc-status" }, "Готово к звонку");
  const orb = h("button", { class: "wc-orb", "aria-label": "Начать разговор" }, icon("mic"));
  const level = h("i");
  const transcript = h("div", { class: "chat wc-chat" });
  const hint = h("small", {}, "Нажмите на кнопку и скажите «алло» — сначала проверим микрофон. Говорите по-русски, AI можно перебивать.");
  const scenario = h("div", { class: "segmented" },
    h("label", {}, h("input", { type: "radio", name: "scenario", value: "inbound", checked: true }), icon("phone", "sm"), "Клиент звонит"),
    h("label", {}, h("input", { type: "radio", name: "scenario", value: "outbound" }), icon("phoneOut", "sm"), "AI звонит клиенту"));
  const nameInput = h("input", { placeholder: "Имя клиента (для исходящего)", maxlength: 40 });
  let partial = null;

  const end = () => { if (activeCall) activeCall.stop(); };
  const say = (role, text, final) => {
    if (partial && partial.dataset.role === role) partial.remove();
    const el = h("div", { class: "msg " + role, "data-role": role }, h("small", {}, role === "assistant" ? "Наташа (AI)" : "Вы"), text);
    if (!final) { el.classList.add("partial"); partial = el; } else partial = null;
    transcript.append(el); transcript.scrollTop = transcript.scrollHeight;
  };

  orb.addEventListener("click", async () => {
    if (activeCall) return end();
    orb.disabled = true; status.textContent = "Проверяю микрофон…";
    const mic = await checkMicrophone(level);
    if (!mic.ok) { orb.disabled = false; status.textContent = mic.message; return; }
    status.textContent = `Микрофон «${mic.device}» работает ✅ Подключение…`;
    try {
      const [cfg, mod] = await Promise.all([api("/web-call"), import(VAPI_SDK)]);
      const Vapi = mod.default?.default || mod.default;
      const vapi = new Vapi(cfg.public_key);
      activeCall = vapi;
      vapi.on("call-start", () => { status.textContent = "🟢 Разговор идёт"; orb.replaceChildren(icon("square")); orb.classList.add("live"); orb.disabled = false; orb.setAttribute("aria-label", "Завершить"); });
      vapi.on("volume-level", (v) => { level.style.width = Math.min(100, Math.round(v * 140)) + "%"; });
      vapi.on("speech-start", () => { status.textContent = "🗣 Наташа говорит…"; });
      vapi.on("speech-end", () => { status.textContent = "🟢 Слушаю вас…"; });
      vapi.on("message", (m) => { if (m.type === "transcript") say(m.role === "user" ? "user" : "assistant", m.transcript, m.transcriptType === "final"); });
      vapi.on("error", (e) => { status.textContent = "Ошибка: " + (e?.error?.message || e?.message || "соединение"); });
      vapi.on("call-end", () => {
        activeCall = null; orb.classList.remove("live"); orb.replaceChildren(icon("mic")); orb.disabled = false; level.style.width = "0";
        status.textContent = "Звонок завершён. Анализирую разговор…";
        waitForResult(status);
      });
      const mode = scenario.querySelector("input:checked").value;
      const name = nameInput.value.trim();
      // Outbound assistant waits for "Алло" first, exactly like a real outgoing call.
      if (mode === "outbound") await vapi.start(cfg.outbound_assistant_id, { variableValues: { customer_name: name } });
      else await vapi.start(cfg.assistant_id);
      if (mode === "outbound") status.textContent = "Скажите «Алло» — как будто вам позвонили";
    } catch (err) {
      activeCall = null; orb.disabled = false;
      status.textContent = "Не удалось начать: " + err.message;
    }
  });

  openDrawer(h("div", { class: "wc" }, h("h1", {}, "Разговор с AI-менеджером"), hint, scenario, nameInput, orb,
    h("div", { class: "bar wc-level" }, level), status, transcript));
  $("#drawer").dataset.onclose = "webcall";
}

// Pre-flight: permission, device presence and a real signal, with actionable messages.
async function checkMicrophone(level) {
  if (!navigator.mediaDevices?.getUserMedia) return { ok: false, message: "Браузер не поддерживает микрофон. Откройте в Chrome." };
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch (e) {
    const msg = {
      NotAllowedError: "Доступ к микрофону запрещён. Нажмите 🔒 слева от адреса → Микрофон: Разрешить, и проверьте Системные настройки macOS → Конфиденциальность → Микрофон.",
      NotFoundError: "Микрофон не найден. Подключите микрофон или наушники с микрофоном.",
      NotReadableError: "Микрофон занят другим приложением (Zoom, Telegram, Meet). Закройте его и попробуйте снова.",
    }[e.name];
    return { ok: false, message: msg || "Микрофон недоступен: " + e.message };
  }
  const track = stream.getAudioTracks()[0];
  const ctx = new AudioContext();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  ctx.createMediaStreamSource(stream).connect(analyser);
  const buf = new Float32Array(analyser.fftSize);
  const label = track.label || "микрофон по умолчанию";
  let peakDb = -120;
  const status = document.querySelector(".wc-status");
  if (status) status.textContent = `🎙 Скажите «алло» — проверяю «${label}»…`;
  const until = performance.now() + 4000;
  while (performance.now() < until) {
    analyser.getFloatTimeDomainData(buf);
    const rms = Math.sqrt(buf.reduce((a, v) => a + v * v, 0) / buf.length);
    const db = rms > 0 ? 20 * Math.log10(rms) : -120;
    peakDb = Math.max(peakDb, db);
    level.style.width = Math.max(0, Math.min(100, Math.round((db + 60) * 2))) + "%";
    if (peakDb > -35) break; // heard real speech
    await new Promise((r) => setTimeout(r, 50));
  }
  stream.getTracks().forEach((t) => t.stop());
  ctx.close();
  level.style.width = "0";
  if (track.muted || peakDb <= -35) {
    return { ok: false, message: `Голос не слышен через «${label}» (уровень ${peakDb.toFixed(0)} dB). Выберите правильный микрофон: chrome://settings/content/microphone или Системные настройки → Звук → Вход, и попробуйте снова.` };
  }
  return { ok: true, device: track.label };
}

async function waitForResult(status) {
  const since = new Date(Date.now() - 10 * 60 * 1000).toISOString();
  for (let i = 0; i < 20; i++) {
    await new Promise((r) => setTimeout(r, 3000));
    try {
      const data = await api("/calls?limit=1&since=" + encodeURIComponent(since));
      const c = data.items[0];
      if (c && c.ended_at && Date.now() - new Date(c.ended_at).getTime() < 5 * 60 * 1000) {
        status.textContent = "Готово ✅"; toast(c.lead_status === "HOT" ? "🔥 HOT-лид! Карточка отправлена в Telegram" : "Звонок обработан");
        return openCall(c.id);
      }
    } catch { /* keep polling */ }
  }
  status.textContent = "Результат пока не пришёл — проверьте раздел «Звонки» через минуту.";
}

// ---------------------------------------------------------------- shell
async function route() {
  const name = (location.hash || "#overview").slice(1);
  const view = views[name] ? name : "overview";
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === view));
  const root = h("div");
  if (!$("#view").firstChild || $("#view").dataset.view !== view) {
    $("#view").replaceChildren(h("div", {}, h("div", { class: "skeleton", style: "height:34px;width:220px;margin-bottom:22px" }),
      h("div", { class: "grid kpis" }, [1, 2, 3, 4].map(() => h("div", { class: "skeleton", style: "height:112px" }))),
      h("div", { class: "skeleton", style: "height:260px;margin-top:14px" })));
  }
  $("#view").dataset.view = view;
  $("#app").classList.remove("nav-open");
  try { await views[view](root); } catch (e) { root.replaceChildren(h("div", { class: "card empty" }, "Не удалось загрузить: " + e.message)); }
  $("#view").replaceChildren(root);
}

function showLogin() { clearInterval(start.timer); $("#app").hidden = true; $("#login").hidden = false; }

async function start() {
  try { state.me = await api("/me"); } catch { return showLogin(); }
  $("#tenant-name").textContent = state.me.name;
  $("#tenant-name-mobile").textContent = state.me.name;
  $("#login").hidden = true; $("#app").hidden = false;
  route();
  clearInterval(start.timer);
  start.timer = setInterval(() => { if (document.visibilityState === "visible" && $("#drawer").hidden && ["", "#overview", "#calls"].includes(location.hash)) route(); }, 15000);
}

async function logout() {
  try { await api("/auth/logout", { method: "POST" }); } catch { /* already logged out */ }
  showLogin();
}

$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const er = $("#login-error"); er.hidden = true;
  try {
    await api("/auth/login", { method: "POST", body: JSON.stringify({ email: $("#email").value, password: $("#password").value }) });
    $("#password").value = "";
    start();
  } catch (err) {
    er.textContent = /Too many/.test(err.message) ? "Слишком много попыток. Подождите 5 минут." : "Неверный email или пароль";
    er.hidden = false;
  }
});
$("#logout").addEventListener("click", logout);
$("#menu").addEventListener("click", () => $("#app").classList.toggle("nav-open"));
$("#theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
  const next = dark ? "light" : "dark";
  applyTheme(next);
  try { localStorage.setItem("ase_theme", next); } catch { /* private mode */ }
});
hydrateIcons();
document.addEventListener("click", (e) => { if (e.target.closest("[data-close]")) closeDrawer(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
window.addEventListener("hashchange", () => { state.callsOffset = 0; route(); });
start();
