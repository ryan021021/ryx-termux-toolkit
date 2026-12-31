"use strict";
// O enxame, o que fica sempre ligado e a ficha que os outros abrem. As leituras deles moram aqui.

let shop = null; // a vitrine da loja
let crew = null; // agentes, modelos prontos e programas de IA
let bots = null;
let keyring = null; // contas de IA
let works = null; // projetos e repositórios baixados
let gits = null; // achados no GitHub
let shelves = null; // estantes de arquivos e lixeira
let folder = null; // a pasta aberta
let where = { shelf: "", path: "" };
let measures = null; // as últimas 24 horas
let updates = null; // null: não perguntei ainda
let category = "";
let sought = "";
let packages = null; // achados fora da vitrine
let installer = null; // convite do navegador para instalar o app

const icon = (name) => svg("svg", { "aria-hidden": "true" }, undefined, [svg("use", { href: `#i-${name}` })]);
const note = (text) => el("p", { class: "meta", text });
const press = (text, on, look) => el("button", { type: "button", class: look, text, on });
const out = (href, text, look) => el("a", { class: `press ${look || ""}`, href, target: "_blank", rel: "noreferrer", text });
const APP = /\bKrakenApp\/\d/.test(navigator.userAgent); // dentro do app, um toque abre o Termux
const web = (text) => Boolean(text) && el("a", { href: text }).protocol === "https:"; // só endereço seguro vira link

// ---- ficha: a janela para ver um item ou preencher um pedido ------------------------------------

function sheet(title, ...parts) {
  $("t-ficha").textContent = title;
  $("corpo-ficha").replaceChildren(...parts.flat().filter(Boolean));
  if (!$("ficha").open) $("ficha").showModal();
}

/** Formulário da ficha. `send` recebe os valores; se der erro, o texto aparece e nada se perde. */
function form(fields, button, send, extra) {
  const wrong = el("p", { class: "why bad", role: "alert" });
  const go = el("button", { type: "submit", class: "main", text: button });
  const boxes = fields.map((field) => entry({ ...field, id: `ficha-${field.name}` }));
  const body = el("form", { class: "ask", autocomplete: "off" }, boxes, extra || null, wrong, go);
  body.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (go.disabled) return;
    const given = Object.fromEntries(fields.map((field) => [field.name, tidy(field, $(`ficha-${field.name}`))]));
    go.disabled = true;
    go.textContent = "Um momento…";
    wrong.textContent = "";
    try { await send(given); } catch (error) {
      if (!(error instanceof PanelError)) throw error;
      wrong.textContent = error.message;
    }
    go.disabled = false;
    go.textContent = button;
  });
  return body;
}

// ---- o enxame -----------------------------------------------------------------------------------

/** O servidor inteiro num desenho: este celular no meio e tudo o que está ligado a ele. */
function drawMap(now) {
  const chip = (look, text, href) => el("li", {}, el("a", { href, class: look[0] }, el("span", { class: "mark", "aria-hidden": "true", text: look[1] }), el("span", { text }), el("span", { class: "hide", text: `, ${look[2].toLowerCase()}` })));
  const lane = (name, sign, href, items, ask) => el("li", { class: items.some((item) => item[0][0] === "ok") ? "live" : null },
    el("a", { class: "lane", href }, icon(sign), el("span", { class: "what", text: name }), el("span", { class: "meta", text: items.length ? number(items.length) : "nenhum" })),
    el("ul", { class: "chips" }, items.slice(0, 12).map(([look, text]) => chip(look, text, href)), items.length > 12 ? el("li", {}, el("a", { href, text: `e mais ${items.length - 12}` })) : null,
      items.length ? null : el("li", {}, el("a", { class: "add", href, text: ask }))));
  const on = (flag) => (flag ? ["ok", "●", "Ligado"] : ["off", "○", "Pausado"]);
  const service = { RUNNING: ["ok", "●", "No ar"], FAILING: ["bad", "×", "Caindo"], STOPPED: ["off", "○", "Parado"] };
  const peer = { ONLINE: ["ok", "●", "Respondeu"], OFFLINE: ["bad", "×", "Não respondeu"] };
  const maybe = ["unknown", "?", "Desconhecido"];
  return [el("div", { class: "swarm" },
    el("div", { class: "core" }, icon("celular"), el("p", { class: "what", text: now.name }), note(now.up)),
    el("ul", { class: "lanes" },
      lane("Aparelhos", "rede", "#mesh", now.peers.map((item) => [peer[item.presence] || maybe, item.name]), "Juntar outro celular"),
      lane("Quem pensa", "ia", "#contas", now.brains.map((name) => [["ok", "●", "Configurado"], name]), "Entrar numa conta de IA"),
      lane("Agentes", "agente", "#agentes", now.crew.map((item) => [on(item.on), item.name]), "Criar um agente"),
      lane("Bots", "bot", "#bots", now.bots.map((item) => [on(item.on), item.name]), "Ligar um bot"),
      lane("Serviços", "servico", "#servicos", now.services.map((item) => [service[item.state] || maybe, item.name]), "Pôr algo no ar")))];
}

function swarm() {
  const { server, mesh, hub, ai, phone } = latest;
  const services = server.services || [];
  const up = services.filter((item) => item.state === "RUNNING").length;
  return {
    status: "ok",
    name: phone.name || (latest.is_termux ? "Este celular" : "Este aparelho"),
    up: services.length ? `${number(up)} de ${plural(services.length, "serviço", "serviços")} no ar` : "Sem serviço no ar",
    services: [...services].sort(byUrgency).map(({ name, state }) => ({ name, state })),
    peers: (mesh.peers || []).filter((item) => item.state === "AUTHORIZED").map(({ name, presence }) => ({ name, presence })),
    brains: (ai.adapters || []).filter((item) => item.name !== "rules" && canTalk(item) && item.state !== "UNAVAILABLE").map((item) => brainName(item.name)),
    crew: hub.crew || [],
    bots: [...(hub.bot ? [{ name: "controle", on: true }] : []), ...(hub.personas || [])],
  };
}

// ---- sempre ligado ------------------------------------------------------------------------------

const LEVEL = { info: ["info", "·", "Informação"], aviso: ["warn", "!", "Aviso"], grave: ["bad", "×", "Problema"] };

const happened = (items) => el("ul", { class: "timeline" }, items.map((item) => {
  const [tone, mark, label] = LEVEL[item.level] || LEVEL.info;
  return el("li", {}, el("span", { class: `mark ${tone}`, role: "img", "aria-label": label, text: mark }), el("p", { class: "why", text: item.text }), when(item.at));
}));

const noGuard = "A guarda ainda não anotou nada. Ela começa depois de “Ligar o que falta”.";

function drawEvents(server, few) {
  const items = server.always?.guard.events || [];
  return items.length ? [happened(few ? items.slice(0, 6) : items)] : [el("p", { class: "quiet", text: noGuard })];
}

function drawGuarantees(server, phone) {
  if (!server.always) return [empty("Isto é medido no Termux do celular.")];
  const every = [...server.always.checks, ...(phone.checks || [])];
  const seen = new Set();
  const items = every.filter((item) => !seen.has(item.name) && seen.add(item.name)).sort((one, two) => one.ok - two.ok);
  const good = items.filter((item) => item.ok).length;
  return [el("p", { class: "say", text: `${number(good)} de ${number(items.length)} garantias de pé.` }),
    el("ul", { class: "steps" }, items.map((item) => el("li", { class: item.ok ? "done" : null },
      el("span", { class: `mark ${item.ok ? "" : "warn"}`, role: "img", "aria-label": item.ok ? "certo" : "falta", text: item.ok ? "✓" : "!" }),
      el("div", {}, el("p", { class: "what", text: item.name }), note(item.detail),
        item.ok || !item.how ? null : /^(ryx|pkg) /.test(item.how) ? copyable(item.how) : el("p", { class: "why", text: item.how })))))];
}

function drawGuard(server) {
  const found = server.always?.guard;
  if (!found) return [empty("Isto é medido no Termux do celular.")];
  const rate = (name, part) => el("div", {}, el("dt", { text: name }), el("dd", { class: part ? null : "unknown", text: part ? `${number(part.percent, 1)}%` : "sem medida" }),
    part ? el("dd", { class: "meta" }, "medido desde ", when(part.since, true)) : null);
  const gaps = [...(found.week?.gaps || [])].reverse().slice(0, 5);
  return [status(found.alive ? ["ok", "✓", "Guarda de pé"] : ["warn", "!", "Guarda parada"]),
    el("dl", { class: "facts" }, rate("Últimas 24 horas", found.day), rate("7 dias", found.week)),
    gaps.length ? el("div", {}, note("Ficou fora do ar:"), el("ul", { class: "timeline" }, gaps.map((gap) => el("li", {}, el("span", { class: "mark warn", "aria-hidden": "true", text: "!" }), el("p", { class: "why", text: span(gap.seconds) }), when(gap.from, true))))) : null];
}

function drawDay(found) {
  const rows = found.rows.map((row) => ({ at: row.at * 1000, battery: row.battery, heat: row.temperature, load: row.load,
    memory: known(row.mem_free) && row.mem_total ? 100 - (100 * row.mem_free) / row.mem_total : null }));
  if (rows.length < 2) return [el("p", { class: "quiet", text: `A guarda grava uma medida a cada ${span(found.every)}. O gráfico aparece com as duas primeiras.` })];
  const last = rows[rows.length - 1];
  const one = (key, name, tone, limit, low, high, said) => (rows.some((row) => known(row[key])) ? el("figure", {}, el("figcaption", {}, el("span", { class: "label", text: name }), el("span", { class: "big", text: known(last[key]) ? said(last[key]) : "–" })), chart(rows, key, name, tone, limit, low, high, said)) : null);
  const percent = (value) => `${number(value)}%`;
  return [el("div", { class: "charts" }, one("battery", "Bateria", "main", 20, 0, 100, percent), one("memory", "Memória", "main", 85, 0, 100, percent),
    one("heat", "Temperatura", "cold", 42, 15, 55, (value) => `${number(value, 1)}°`), one("load", "Carga", "cold", null, 0, 100, percent))];
}
