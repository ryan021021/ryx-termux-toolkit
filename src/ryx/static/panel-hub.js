"use strict";
// O que se liga e se cria: enxame, garantias, projetos, arquivos, loja, contas, agentes, bots e mesh.
// Roda depois do panel.js e usa as peças dele; é este arquivo que dá a partida, no fim.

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

// ---- git ----------------------------------------------------------------------------------------

/** Endereço colado vai direto ao pedido de baixar; texto pergunta ao GitHub, só quando a pessoa manda. */
async function searchGit(event) {
  event.preventDefault();
  const asked = $("texto-git").value.trim();
  if (/^https:/i.test(asked)) { openAction("projects.get", { repo: asked }); return; }
  if (asked.length < 2) { notice("Escreva o que procura, ou cole um endereço https.", true); return; }
  gits = { asked };
  paintHub();
  let found;
  try { found = await ask(`/api/projects/search?text=${encodeURIComponent(asked)}`); } catch (error) { found = { error: error.message }; }
  if (gits.asked === asked) { gits = { asked, ...found }; paintHub(); }
}

function drawGits(now) {
  if (!now.asked) return [];
  if (now.error) return [el("section", {}, el("p", { class: "quiet", text: now.error }))];
  if (!now.items) return [el("section", {}, el("p", { class: "quiet", text: "Perguntando ao GitHub…" }))];
  if (!now.items.length) return [el("section", {}, el("p", { class: "quiet", text: "Nenhum repositório público com esse texto." }))];
  return [el("section", {}, el("h2", { text: `No GitHub: ${now.asked}` }), el("ul", { class: "crew" }, now.items.map((item) => el("li", {},
    el("div", { class: "title" }, el("h3", { text: item.name }), item.have ? status(["ok", "✓", "Baixado"]) : item.archived ? status(["warn", "!", "Sem manutenção"]) : null),
    item.about ? el("p", { class: "why", text: item.about }) : null,
    note([known(item.stars) ? plural(item.stars, "estrela", "estrelas") : null, item.language, known(item.mb) ? `${number(item.mb)} MB` : null, item.license ? `licença ${item.license}` : "sem licença declarada", item.day ? `mexido em ${item.day.split("-").reverse().join("/")}` : null].filter(Boolean).join(" · ")),
    el("div", { class: "orders" }, item.have ? null : doing("projects.get", "Baixar", { repo: item.url }, "main"), out(item.url, "Ver no GitHub", "plain"))))),
    el("p", { class: "quiet", text: "São programas de outras pessoas: olhe quem fez antes de pôr no ar." }))];
}

function drawClones(items) {
  if (!items.length) return [el("p", { class: "quiet", text: "Nada baixado ainda. Busque acima, ou cole o endereço de um repositório." })];
  return [el("ul", { class: "crew" }, items.map((item) => el("li", {},
    el("div", { class: "title" }, el("h3", { text: item.name }), item.project ? status(["ok", "●", "Publicado"]) : item.kind ? status(["info", "·", item.kind]) : null),
    item.source ? note(`De ${item.source}`) : null, item.at ? el("p", { class: "meta" }, "baixado ou conferido ", when(item.at)) : null,
    item.kind ? null : note("Não reconheci um programa para pôr no ar. Dá para ver os arquivos e usar pelo Termux."),
    el("div", { class: "orders" }, item.kind && !item.project ? doing("projects.serve", "Pôr no ar", { clone: item.name }, "main") : null,
      press("Ver arquivos", () => { where = { shelf: "git", path: item.name }; location.hash = "arquivos"; }, item.kind && !item.project ? null : "main"),
      doing("projects.pull", "Buscar mudanças", { clone: item.name }), doing("projects.drop", "Apagar", { clone: item.name }, "plain")))))];
}

// ---- projetos -----------------------------------------------------------------------------------

function drawProjects(list) {
  const cards = list.items.map((item) => el("li", {},
    el("div", { class: "title" }, el("h3", { text: item.name }), status(SERVICE[item.state] || ["off", "–", "Sem serviço"])),
    el("p", { class: "meta" }, `${item.kind || "sem versão"} · porta ${item.port} · ${plural(item.versions, "versão guardada", "versões guardadas")}`, item.at ? [" · publicado ", when(item.at)] : null),
    note(`De ${item.source}`), item.variables.length ? note(`Variáveis: ${item.variables.join(", ")}`) : null,
    el("div", { class: "orders" }, item.url && item.state === "RUNNING" ? out(item.url, "Abrir", "main") : null, doing("projects.update", "Atualizar", { project: item.name }),
      item.versions > 1 ? doing("projects.rollback", "Voltar versão", { project: item.name }, "plain") : null, press("Registro", () => openLog(item.service), "plain"), doing("projects.remove", "Tirar do ar", { project: item.name }, "plain"))));
  return [cards.length ? el("ul", { class: "crew" }, cards) : el("p", { class: "say", text: "Nenhum projeto no ar. Baixe um repositório e toque em Pôr no ar." }),
    el("p", { class: "quiet", text: "O ryx acha sozinho se é site, Node ou Python, cria o serviço e guarda a versão anterior. Para publicar uma pasta sua, use o terminal:" }),
    copyable("ryx projects deploy meu-site ~/minha-pasta --apply --yes")];
}

// ---- arquivos -----------------------------------------------------------------------------------

const bytes = (value) => (!known(value) ? "" : value < 1024 ? `${number(value)} B` : value < 1048576 ? `${number(value / 1024)} KB` : size(value / 1048576));
const inside = (name) => (where.path ? `${where.path}/${name}` : name);
const address = (path) => `shelf=${encodeURIComponent(where.shelf)}&path=${encodeURIComponent(path)}`;

function goFolder(shelf, path) {
  where = { shelf, path };
  loadFolder();
}

async function loadFolder() {
  const asked = { ...where };
  let found;
  try { found = { status: "ok", ...(await ask(`/api/files/list?${address(where.path)}`)) }; } catch (error) { found = { status: "error", detail: error.message }; }
  if (asked.shelf !== where.shelf || asked.path !== where.path) return;
  folder = found;
  paintHub();
}

/** Faz, avisa e lê a pasta de novo. */
async function change(path, body, said) {
  await ask(path, { shelf: where.shelf, ...body });
  notice(said);
  await loadHub();
}
const tryChange = (...args) => change(...args).catch((error) => notice(error.message, true));

function drawFiles(list, limits) {
  if (list.status === "none") return [el("p", { class: "quiet", text: "Escolha uma pasta." })];
  const rows = list.items.map((item) => {
    const path = inside(item.name);
    const isFolder = item.kind === "pasta";
    const open = isFolder ? () => goFolder(where.shelf, path) : item.size <= limits.text ? () => editText(path) : null;
    return el("li", {}, icon(isFolder ? "pasta" : "arquivo"),
      open ? el("button", { type: "button", class: "plain name-link", text: item.name, on: open }) : el("span", { class: "what", text: item.name }),
      el("span", { class: "meta" }, `${isFolder ? "pasta" : item.kind === "atalho" ? "atalho" : bytes(item.size)} · `, when(item.at)),
      el("div", { class: "do" }, item.kind === "arquivo" ? el("a", { class: "press plain", href: `/baixar?${address(path)}`, download: item.name, text: "Baixar" }) : null,
        list.writable ? [press("Mover", () => renameFile(path), "plain"), press("Apagar", () => tryChange("/api/files/trash", { path }, `${item.name} foi para a lixeira.`), "plain")] : null));
  });
  return [rows.length ? el("ul", { class: "files" }, rows) : el("p", { class: "quiet", text: "Pasta vazia. Arraste arquivos para cá ou toque em Enviar." }),
    list.more ? note("Pasta grande: mostro só uma parte.") : null, list.writable ? null : note("Esta pasta é só para olhar e baixar.")];
}

function drawTrash(items) {
  if (!items.length) return [el("p", { class: "quiet", text: "Vazia." })];
  return [lines(items.map((item) => el("li", {}, el("span", { class: "what", text: item.path }), el("p", { class: "meta" }, "apagado ", when(item.at)),
    press("Devolver", async () => {
      try { await ask("/api/files/restore", { shelf: item.shelf, id: item.id }); notice(`${item.path} voltou.`); await loadHub(); } catch (error) { notice(error.message, true); }
    }))))];
}

const renameFile = (path) => sheet("Mover ou mudar o nome", form([{ name: "target", label: "Novo caminho nesta estante", value: path }], "Mover", async ({ target }) => {
  await change("/api/files/move", { path, target }, "Movido.");
  $("ficha").close();
}));

async function editText(path) {
  let found = { text: "", base: "" };
  if (path) {
    try { found = await ask(`/api/files/read?${address(path)}`); } catch (error) { notice(error.message, true); return; }
  }
  const area = el("textarea", { class: "editor", rows: 18, spellcheck: "false", "aria-label": "Texto do arquivo", text: found.text });
  if (!folder.writable) { area.readOnly = true; sheet(path, area); return; }
  sheet(path || "Novo texto", form(path ? [] : [{ name: "name", label: "Nome do arquivo", hint: "notas.txt" }], "Salvar", async ({ name }) => {
    const target = path || inside(name);
    await change("/api/files/save", { path: target, text: area.value, base: found.base }, `${target} salvo.`);
    $("ficha").close();
  }, area));
}

/** Um por vez: o celular grava devagar e o servidor recusa muitos envios juntos. */
async function sendFiles(list) {
  if (!folder?.writable) { notice("Abra uma pasta que aceite arquivos.", true); return; }
  for (const file of list) {
    const target = `/api/files/upload?${address(inside(file.name))}`;
    try {
      await new Promise((done, fail) => {
        const request = new XMLHttpRequest();
        request.open("POST", target);
        request.setRequestHeader("Content-Type", "application/octet-stream");
        request.setRequestHeader("X-Ryx-CSRF", csrf);
        request.upload.addEventListener("progress", (event) => notice(`Enviando ${file.name}: ${number((100 * event.loaded) / Math.max(1, event.total))}%`));
        request.addEventListener("error", () => fail(new PanelError(`${file.name}: a conexão caiu no envio.`)));
        request.addEventListener("load", () => {
          if (request.status === 200) { done(); return; }
          let said = "o painel recusou o envio";
          try { said = JSON.parse(request.responseText).error || said; } catch { /* resposta sem JSON: fica o texto de cima */ }
          fail(new PanelError(`${file.name}: ${said}`));
        });
        request.send(file);
      });
    } catch (error) {
      notice(error.message, true);
      await loadHub();
      return;
    }
  }
  notice(list.length === 1 ? `${list[0].name} enviado.` : `${number(list.length)} arquivos enviados.`);
  await loadHub();
}

// ---- loja ---------------------------------------------------------------------------------------

const TONES = ["ok", "info", "warn", "text", "bad"];
const tile = (name, at) => el("span", { class: `tile ${TONES[at % TONES.length]}`, "aria-hidden": "true", text: name.replace(/[^\p{L}\p{N}]/gu, "").slice(0, 2) });

/** `open`: já estamos na página do app, onde o resto dos botões fica embaixo. */
function appOrders(item, open) {
  if (!shop.ready) return [];
  if (!item.installed) return [item.serves ? doing("store.start", "Instalar e pôr no ar", { app: item.id }) : doing("store.install", "Instalar", { app: item.package })];
  const up = item.service === "RUNNING";
  return [item.update ? doing("store.install", "Atualizar", { app: item.id }) : null, up && item.url ? out(item.url, "Abrir", "main") : null, item.serves && !up ? doing("store.serve", "Pôr no ar", { app: item.id }, "main") : null,
    item.serves ? (open ? null : press("Cuidar", () => openApp(item.id), "plain")) : doing("store.remove", "Desinstalar", { app: item.package }, "plain")];
}

const appLink = (id) => {
  const url = shop?.items?.find((one) => one.id === id)?.url;
  return url ? out(url, "Abrir o app", "main") : null;
};

/** O que dá para fazer com um app instalado que fica no ar. */
function careApp(item) {
  if (!shop.ready || !item.installed || !item.serves) return null;
  const service = (latest?.server?.services || []).find((one) => one.name === item.unit);
  const order = (action) => press(ORDER[action].button, () => { $("ficha").close(); orderService(service, action); }, null);
  return el("section", {}, service ? el("p", { class: "meta" }, status(SERVICE[service.state] || UNKNOWN), uses(item.unit)) : null, el("div", { class: "orders" }, service ? (service.state === "STOPPED" ? order("start") : [order("restart"), order("stop")]) : null,
    service ? press("Registro", () => { $("ficha").close(); openLog(item.unit); }, "plain") : null, doing("store.remove", "Desinstalar", { app: item.package }, "plain")));
}

/** Os dados do app: quanto ocupam, a senha da primeira vez e as cópias. */
function appData(item, data) {
  if (!data || !known(data.bytes)) return [];
  const secret = data.secret && press("Ver a senha", () => { where = { shelf: "apps", path: item.id }; editText(`${item.id}/senha.txt`); }, null);
  return [el("h3", { text: "Dados" }), note(`Ocupam ${bytes(data.bytes)} neste celular.`),
    el("div", { class: "orders" }, secret || null, doing("store.copy", "Fazer uma cópia", { app: item.id })),
    data.copies.length ? lines(data.copies.map((copy) => el("li", {}, el("p", { class: "what" }, when(copy.at, true)), note(bytes(copy.bytes)), doing("store.restore", "Voltar para esta", { app: item.id, copy: copy.name }, "plain")))) : note("Nenhuma cópia ainda.")];
}

function appCard(item, at) {
  const up = item.service === "RUNNING";
  const said = item.installed ? (up ? "no ar" : item.update ? "tem versão nova" : "instalado") : `${number(item.mb)} MB`;
  return el("li", {}, tile(item.name, at),
    el("button", { type: "button", class: "about", "aria-label": `Sobre ${item.name}`, on: () => openApp(item.id) }, el("span", { class: "what", text: item.name }), el("span", { class: "meta", text: item.about })),
    el("p", { class: `size ${up ? "ok" : ""}`, text: said }), el("div", { class: "orders" }, appOrders(item)));
}

/** A página do app: o que é, quanto ocupa, de onde vem e como usar. */
async function openApp(id) {
  if (!shop) { location.hash = "loja"; await loadHub(); }
  const item = shop?.items?.find((one) => one.id === id);
  if (!item) return;
  const more = el("section", {}, el("p", { class: "quiet", text: "Lendo a ficha do pacote…" }));
  const kept = el("section", {});
  sheet(item.name, el("p", { class: "say", text: item.about }), item.note ? el("p", { class: "why", text: item.note }) : null,
    item.start ? el("div", {}, note("Para abrir no terminal:"), copyable(item.start)) : null,
    item.update ? note(`Versão nova: ${item.update}`) : null, item.ram ? note(`Usa uns ${number(item.ram)} MB de memória.`) : null,
    item.serves ? note(item.url ? `Abre no navegador, em ${item.address}, só neste celular.` : `Atende outros programas em ${item.address}, só neste celular.`) : null,
    el("div", { class: "orders" }, appOrders(item, true)), careApp(item), kept, more);
  try {
    const found = await ask(`/api/store/info?name=${encodeURIComponent(item.package)}`);
    kept.replaceChildren(...appData(item, found.data));
    const origin = found.tried ? note(`Vem do ${item.from}, na versão que foi aberta num celular em ${found.tried.split("-").reverse().join("/")}. Nada do pacote executa durante a instalação.`) : null;
    more.replaceChildren(el("h3", { text: "Pacote" }), tiles([["Versão", found.version], ["Ocupa", known(found.mb) ? size(found.mb) : null], ...(found.tried ? [] : [["Baixa", known(found.download_mb) ? size(found.download_mb) : null]])]),
      ...[origin, found.depends.length ? note(`Precisa de: ${found.depends.join(", ")}`) : null, found.keeper ? note(`Empacotado por ${found.keeper}`) : null,
        web(found.site) ? el("p", {}, el("a", { href: found.site, target: "_blank", rel: "noreferrer", text: "Site do programa" })) : null].filter(Boolean));
  } catch (error) {
    more.replaceChildren(note(error.message));
  }
}

/** O conjunto que tem serviço sobe inteiro com um toque; o de terminal só instala. */
function kitOrder(kit, ready) {
  const full = kit.missing === 0;
  if (full && kit.up === kit.serves) return status(["ok", kit.serves ? "●" : "✓", kit.serves ? "Tudo no ar" : "Completo"]);
  if (!ready) return note(`${number(kit.mb)} MB`);
  if (kit.serves) return doing("store.kit_up", full ? kit.up ? "Subir o que falta" : "Pôr no ar" : "Instalar e pôr no ar", { kit: kit.id });
  const none = kit.missing === null || kit.missing === kit.apps.length;
  return doing("store.kit", none ? `Instalar os ${kit.apps.length}` : kit.missing === 1 ? "Instalar o que falta" : `Instalar os ${kit.missing} que faltam`, { kit: kit.id });
}

const drawKits = (list) => (!list.kits.length ? [] : [el("section", {}, el("h2", { text: "Servidores e conjuntos prontos" }), el("ul", { class: "kits" }, list.kits.map((kit) => el("li", {},
  el("p", { class: "what", text: kit.name }), note(kit.about), el("p", { class: "why", text: kit.apps.join(", ") }), kitOrder(kit, list.ready)))))]);

function drawUpdates(now) {
  if (!now.ready) return [];
  if (now.error) return [el("div", { class: "banner" }, el("p", { text: now.error }))];
  if (!now.items) return [el("div", { class: "banner calm" }, el("p", { text: "Vendo se há atualização…" }))];
  const daily = doing("store.auto", now.auto ? "Atualiza sozinho: ligado" : "Atualizar sozinho todo dia", {}, "plain");
  if (!now.items.length) return [el("div", { class: "banner calm" }, el("p", { text: "Tudo atualizado, pela lista que o celular já baixou." }), daily)];
  return [el("div", { class: "banner" }, el("div", {}, el("p", { class: "what", text: `${plural(now.items.length, "atualização", "atualizações")} para instalar` }), note(now.items.slice(0, 8).map((item) => item.name).join(", ") + (now.items.length > 8 ? "…" : ""))),
    el("div", { class: "orders" }, doing("store.update", "Atualizar tudo", {}, "main"), daily))];
}

/** O que mais muda o celular num servidor, em destaque enquanto a pessoa não tem. */
const STARS = [["openclaw", "Um assistente que não dorme"], ["ollama", "IA rodando aqui dentro"], ["node-red", "O celular trabalha por você"], ["navidrome", "A sua música, sem mensalidade"], ["forgejo", "O seu GitHub, em casa"], ["pocketbase", "O servidor do seu app"], ["radicale", "Agenda sem nuvem dos outros"]];
function drawStars(items, groups) {
  const stars = STARS.map(([id, say]) => [items.find((item) => item.id === id), say]).filter(([item]) => item && !item.installed).slice(0, 3);
  return stars.length ? el("ul", { class: "stars" }, stars.map(([item, say]) => el("li", {}, tile(item.name, groups.indexOf(item.group)),
    el("p", { class: "what", text: say }), el("p", { class: "why" }, el("b", { text: item.name }), `. ${item.about}`),
    el("div", { class: "orders" }, appOrders(item), press("Saber mais", () => openApp(item.id), "plain"))))) : null;
}

function drawShop(list, now) {
  const groups = [...new Set(list.items.map((item) => item.group))];
  const words = plain(now.sought).split(/\s+/).filter(Boolean);
  const mine = list.items.filter((item) => item.installed);
  const pick = (name, count) => el("button", { type: "button", id: `g-${name || "tudo"}`, "aria-pressed": String(name === now.category), on: () => { category = name; paintHub(); } }, `${name || "Tudo"} `, el("b", { text: number(count) }));
  const fits = (item) => words.every((word) => plain(`${item.name} ${item.id} ${item.about} ${item.group}`).includes(word)) && (!now.category || (now.category === "Instalados" ? item.installed : now.category === "Abrem no navegador" ? item.url : item.group === now.category));
  const found = list.items.filter(fits);
  return [list.ready ? null : el("p", { class: "banner", text: "Aqui é só a vitrine: instalar funciona no Termux do celular." }),
    el("div", { class: "filters", role: "group", "aria-label": "Categorias" }, pick("", list.items.length), mine.length ? pick("Instalados", mine.length) : null, pick("Abrem no navegador", list.items.filter((item) => item.url).length), groups.map((name) => pick(name, list.items.filter((item) => item.group === name).length))),
    ...(words.length || now.category ? [] : [drawStars(list.items, groups)]),
    ...groups.map((name, at) => {
      const items = found.filter((item) => item.group === name);
      if (!items.length) return null;
      const all = items.length > 3 && !words.length && !now.category;
      return el("section", {}, el("div", { class: "shelf-title" }, el("h2", { text: name }), all ? press("Ver todos", () => { category = name; paintHub(); $("achar-app").scrollIntoView(); }, "plain") : null),
        el("ul", { class: all ? "apps shelf" : "apps", tabindex: all ? "0" : null, "aria-label": all ? `${name}: role para o lado` : null }, items.map((item) => appCard(item, at))));
    }),
    found.length ? null : el("p", { class: "quiet", text: "Nada na vitrine com esse nome." })];
}

/** Uma linha por fonte: quantos programas ela traz, e o botão que liga a fonte inteira. */
const drawSources = (rows) => el("ul", { class: "kits sources", tabindex: "0", "aria-label": "Fontes: role para o lado" }, rows.map((item) => el("li", {},
  el("p", { class: "what", text: item.name }), note(item.about),
  item.on ? status(["ok", "✓", known(item.count) ? plural(item.count, "pacote", "pacotes") : "Ligada"]) : null,
  el("div", { class: "orders" }, item.on && item.count ? press(browse.source === item.id ? "Ver todas as fontes" : "Ver só esta", () => leaf({ source: browse.source === item.id ? "" : item.id, subject: "" }), "plain") : null,
    item.fixed ? null : doing("store.source", item.on ? "Desligar" : "Ligar", { source: item.id, power: item.on ? "off" : "on" }, "plain")))));

function drawPackages(now) {
  if (now.error) return [el("p", { class: "quiet", text: now.error })];
  if (!now.items) return [];
  const subject = (name, count) => el("button", { type: "button", "aria-pressed": String(name === browse.subject), on: () => leaf({ subject: name }) }, `${name || "Tudo"} `, count ? el("b", { text: number(count) }) : null);
  return [el("section", {}, el("h2", { id: "t-todos", text: sought ? "Em todas as fontes" : "Todos os programas" }),
    sought ? null : drawSources(now.sources),
    now.topics.length > 1 ? el("div", { class: "filters", role: "group", "aria-label": "Assuntos" }, subject("", 0), now.topics.map((item) => subject(item.name, item.count))) : null,
    now.items.length ? note(`${plural(now.total, "programa", "programas")}. A descrição é a do próprio pacote, em inglês.`) : el("p", { class: "quiet", text: "Nenhum programa com esse nome nas fontes ligadas." }),
    lines(now.items.map((item) => el("li", {}, el("span", { class: "what", text: item.id }), note(item.about), note([item.from, known(item.mb) ? size(item.mb) : null].filter(Boolean).join(", ")),
      item.installed ? status(["ok", "✓", "Instalado"]) : doing("store.install", "Instalar", { app: item.id })))),
    now.more ? el("div", {}, press("Mostrar mais", () => readPackages(true))) : null)];
}

const browse = { source: "", subject: "" };
function leaf(change) {
  Object.assign(browse, change);
  readPackages();
}

/** Lê uma página de todos os programas; `more` acrescenta a próxima à lista. */
async function readPackages(more = false) {
  const asked = { text: sought, ...browse, page: more ? packages.page + 1 : 0 };
  const before = more ? packages.items : [];
  let found;
  try { found = await ask(`/api/store/search?${new URLSearchParams(asked)}`); } catch (error) { found = { error: error.message }; }
  if (asked.text !== sought || asked.source !== browse.source || asked.subject !== browse.subject) return;
  packages = found.error ? found : { ...found, items: [...before, ...found.items] };
  paintHub();
}

let typing = 0;
function searchShop() {
  sought = $("achar-app").value.trim();
  paintHub();
  clearTimeout(typing);
  if (sought.length === 1 || !shop?.ready) return;
  browse.subject = "";
  typing = setTimeout(() => readPackages(), 450);
}

// ---- contas -------------------------------------------------------------------------------------

/** Consumo do dia contra o teto que a pessoa pôs. */
function quota(today, daily) {
  const fill = el("i", { class: today >= daily ? "warn" : null });
  fill.style.width = `${Math.min(100, (100 * today) / Math.max(1, daily))}%`;
  return el("div", { class: "quota" }, el("div", { class: "scale", "aria-hidden": "true" }, fill), note(`${number(today)} de ${number(daily)} perguntas hoje`));
}

const talkWith = (brain, text) => press(text, () => { chosen = brain; location.hash = "ia"; paint(); }, "main");

function drawAccounts(list) {
  if (!list.items.length) return [el("p", { class: "say", text: "Nenhuma conta ainda. Com uma delas, os agentes e os bots passam a pensar." })];
  const services = Object.fromEntries(list.providers.map((item) => [item.id, item]));
  return [el("ul", { class: "crew" }, list.items.map((item) => el("li", {},
    el("div", { class: "title" }, el("h3", { text: item.name }), status(item.expired ? ["warn", "!", "O login venceu"] : item.local ? ["ok", "✓", "Neste aparelho"] : ["info", "·", item.service])),
    el("p", { class: "meta" }, "Modelo ", el("code", { text: item.model })), quota(item.today, item.daily),
    el("div", { class: "orders" }, item.expired ? press("Entrar de novo", () => enter(services[item.provider], item.name), "main") : talkWith(item.brain, "Conversar"), doing("accounts.use", "Modelo e limites", { name: item.name, model: item.model, daily: String(item.daily), tokens: String(item.max_tokens) }), doing("accounts.models", "Ver modelos", { name: item.name, find: "" }, "plain"), doing("accounts.remove", "Sair", { name: item.name }, "plain")))))];
}

const drawProviders = (list) => [el("ul", { class: "logins" }, list.providers.map((item, at) => el("li", { class: item.login ? "first" : null }, tile(item.name, at),
  el("div", {}, el("p", { class: "what", text: item.name }), note(item.about)),
  el("div", { class: "orders" }, item.login ? press("Entrar", () => enter(item), "main") : null, press(item.login ? "Usar chave" : item.local ? "Ligar" : item.custom ? "Informar endereço" : "Pôr a chave", () => connect(item), item.login ? "plain" : null))))),
note("A chave fica num arquivo que só este celular lê. Ela não volta para a tela, não vai para o registro e não sai nos backups abertos.")];

function freeName(id) {
  const used = new Set((keyring?.items || []).map((item) => item.name));
  let name = id;
  for (let at = 2; used.has(name); at += 1) name = `${id}-${at}`;
  return name;
}

/** Login no site do serviço. A página de lá devolve a pessoa para cá, já com a conta ligada. */
async function enter(item, name) {
  try {
    const { url } = await ask("/api/accounts/login", { provider: item.id, name: name || freeName(item.id) });
    if (!web(url)) throw new PanelError("O serviço mandou um endereço que não aceito.");
    location.assign(url);
    if (APP) notice("Entre pelo navegador e volte para cá.");
  } catch (error) {
    notice(error.message, true);
  }
}

function connect(item) {
  const fields = [{ name: "name", label: "Nome desta conta", value: freeName(item.id) },
    item.custom ? { name: "url", label: "Endereço da API", hint: "termina em /v1" } : null,
    item.local ? null : { name: "key", label: "Chave", secret: true, optional: item.custom }].filter(Boolean);
  sheet(`Ligar ${item.name}`, el("p", { class: "quiet", text: item.about }),
    web(item.keys) ? el("p", {}, el("a", { href: item.keys, target: "_blank", rel: "noreferrer", text: "Criar a chave no site do serviço" })) : null,
    item.local ? note("O programa precisa estar aberto e com um modelo baixado.") : null,
    form(fields, "Ligar", async (given) => {
      const body = { provider: item.id, name: given.name, url: given.url || "", key: given.key || "", model: "" };
      const found = await ask("/api/accounts/connect", body);
      if (found.done) { connected(found); return; }
      if (!found.models.length) throw new PanelError("A conta respondeu sem nenhum modelo.");
      sheet("Escolha o modelo", el("p", { class: "why", text: "A conta funciona, mas nenhum modelo dela é marcado como grátis. O que você escolher pode ser cobrado pelo serviço." }),
        form([{ name: "model", label: "Modelo", options: found.models.map((one) => ({ value: one.id, text: one.id })) }], "Usar este", async ({ model }) => connected(await ask("/api/accounts/connect", { ...body, model }))));
    }));
}

function connected(found) {
  $("ficha").close();
  notice(`Conta ligada, com o modelo ${found.model}.`);
  loadHub();
  refresh();
  loadActions();
}

const PROGRAM = { AUTHENTICATED: ["ok", "✓", "Conta ligada"], AUTHENTICATION_REQUIRED: ["warn", "!", "Falta entrar"], NOT_VERIFIED: ["info", "·", "Instalado"], UNAVAILABLE: ["off", "–", "Não instalado"] };

/** O app abre o programa no próprio Termux: o login é o dele, e o código nunca passa por aqui. */
const termux = (what, name) => location.assign(`kraken://${what}/${name}`);

function drawTools(list, now) {
  const state = Object.fromEntries(now.programs.map((item) => [item.command, item]));
  const rows = [...list.tools].sort((one, two) => two.found - one.found).map((item) => {
    const [, app] = /^ryx store install (\S+)/.exec(item.install) || [];
    const account = state[item.command];
    const can = item.found && account?.login && account.state !== "AUTHENTICATED";
    const orders = [can && account.device ? doing(APP || !account.code ? "accounts.login" : "accounts.code", "Entrar", { program: item.command }) : can && APP ? press("Entrar", () => termux("entrar", item.command)) : null,
      item.found && account && APP ? press("Abrir", () => termux("abrir", item.command), "plain") : null, !item.found && app ? doing("store.install", "Instalar", { app }) : null];
    return el("li", {}, el("span", { class: "what", text: item.name }),
      el("div", { class: "meta" }, el("p", { text: `${item.about} Conta: ${item.account}.` }), item.found ? el("p", {}, "Abra no terminal com ", command(item.command)) : app ? null : el("p", {}, "Instalar: ", command(item.install)),
        can && !account.device && !APP ? copyable(account.login) : null),
      el("div", { class: "do" }, status(item.found ? PROGRAM[account?.state] || PROGRAM.NOT_VERIFIED : PROGRAM.UNAVAILABLE), orders));
  });
  return [lines(rows), note("Cada programa guarda a própria conta. O ryx só abre o login oficial dele e pergunta como está.")];
}

// ---- agentes ------------------------------------------------------------------------------------

const every = (minutes) => (minutes % 1440 === 0 ? (minutes === 1440 ? "todo dia" : `a cada ${plural(minutes / 1440, "dia", "dias")}`) : minutes % 60 === 0 ? (minutes === 60 ? "de hora em hora" : `a cada ${number(minutes / 60)} horas`) : `a cada ${number(minutes)} min`);
const rhythm = (item, events) => (item.event ? `quando ${events[item.event] || item.event}` : item.at ? `todo dia às ${item.at}` : every(item.every));
const answer = (item) => el("div", { class: `answer ${item.ok ? "" : "error"}` }, el("p", { class: "meta" }, when(item.at), item.ok ? "" : " · falhou"), ...spoken(item.text || ""));

function drawCrew(list) {
  const up = list.service === "RUNNING";
  if (!list.items.length) return [el("p", { class: "say", text: "Nenhum agente ainda. Escolha um pronto aqui embaixo ou crie do seu jeito." })];
  return [up ? el("p", {}, status(["ok", "✓", "No ar neste celular"])) : el("div", { class: "banner" }, el("p", { text: "Os agentes estão criados, mas ninguém está de pé para rodar na hora marcada." }), doing("agents.serve", "Pôr no ar", {}, "main")),
    el("ul", { class: "crew" }, list.items.map((item) => {
      const [last, ...older] = item.history;
      return el("li", {},
        el("div", { class: "title" }, el("h3", { text: item.name }), status(item.enabled ? ["ok", "✓", "Ligado"] : ["off", "–", "Pausado"])),
        el("p", { class: "meta" }, `${brainName(item.brain)}${item.reserve ? `, e ${brainName(item.reserve)} de reserva` : ""} · ${rhythm(item, list.events)}`, item.next_run && up ? [" · próxima ", when(item.next_run)] : null, item.telegram ? " · avisa no Telegram" : null),
        quota(item.today, item.daily),
        last ? answer(last) : el("p", { class: "quiet", text: "Ainda não rodou." }),
        el("div", { class: "orders" }, doing("agents.once", "Rodar agora", { name: item.name }), press("Mudar", () => studio(item)), item.enabled ? doing("agents.pause", "Pausar", { name: item.name }, "plain") : doing("agents.resume", "Voltar a rodar", { name: item.name }, "plain"), doing("agents.remove", "Apagar", { name: item.name }, "plain")),
        el("details", { "data-key": item.name }, el("summary", { id: `a-${item.name}`, text: older.length ? `Pedido e ${plural(older.length, "resposta antiga", "respostas antigas")}` : "Ver o pedido" }), el("p", { class: "why", text: item.task }), item.sources.length ? note(`Lê antes: ${item.sources.join(", ")}`) : null, older.map(answer)));
    }))];
}

function drawTemplates(list) {
  const groups = [...new Set(list.templates.map((item) => item.group))];
  return groups.map((group, at) => el("div", { class: "group" }, el("h3", { text: group }), el("ul", { class: "acts" }, list.templates.filter((item) => item.group === group).map((item) => el("li", {},
    el("button", { type: "button", on: () => studio(null, item) }, tile(item.name, at), el("span", { class: "what", text: item.name }), el("span", { class: "meta", text: item.about }), el("span", { class: "meta when", text: rhythm(item, list.events) })))))));
}

/** O estúdio: o pedido, quem pensa, quando roda, o que lê e até onde vai. */
async function studio(agent, template) {
  if (!catalog || catalog.status !== "ok") await loadActions();
  if (!crew || crew.status !== "ok") { location.hash = "agentes"; await loadHub(); }
  const action = (catalog.items || []).find((item) => item.id === (agent ? "agents.edit" : "agents.create"));
  if (!action || crew?.status !== "ok") { notice(catalog.detail || "Os agentes estão desligados neste aparelho.", true); return; }
  const options = (name) => action.fields.find((field) => field.name === name)?.options || [];
  const start = agent || { name: template?.id || "", task: template?.task || "", brain: "", reserve: "", every: template?.every || 1440, at: template?.at || "", event: template?.event || "", sources: template?.sources || [], daily: 24, save: false, telegram: false };
  const brains = options("brain");
  const box = (id, props, ...rest) => el("input", { id: `e-${id}`, ...props }, ...rest);
  const choice = (id, list, value, none) => el("select", { id: `e-${id}` }, none ? el("option", { value: "", text: none }) : null, list.map((one) => el("option", { value: one.value, text: one.text, selected: String(value) === one.value })));
  const field = (id, label, input, about) => el("div", { class: "field" }, el("label", { for: `e-${id}`, text: label }), input, about ? note(about) : null);
  const tick = (id, label, checked) => el("label", { class: "tick" }, box(id, { type: "checkbox", checked }), el("span", { text: label }));
  const has = (source) => start.sources.includes(source);
  const find = (kind) => (start.sources.find((source) => source.startsWith(`${kind}:`)) || "").slice(kind.length + 1);
  const plainList = (names) => names.map((name) => ({ value: name, text: name }));
  const mode = start.event ? "event" : start.at ? "at" : "every";
  const radio = (value, label, input) => el("label", { class: "pick" }, el("input", { type: "radio", name: "ritmo", value, checked: mode === value }), el("span", { text: label }), input);
  const part = (at, title, ...rest) => el("fieldset", {}, el("legend", {}, el("b", { text: at }), title), rest);
  const wrong = el("p", { class: "why bad", role: "alert" });
  const read = (id) => $(`e-${id}`)?.value.trim() || "";
  const collect = () => {
    const kind = $("corpo-ficha").querySelector("[name=ritmo]:checked").value;
    const sources = [$("e-aparelho").checked ? "aparelho" : "", $("e-memoria").checked ? "memoria" : "", ...["pagina", "arquivo", "registro", "agente"].map((name) => (read(name) ? `${name}:${read(name)}` : ""))].filter(Boolean);
    const given = { name: read("name"), brain: read("brain"), reserve: read("reserve"), task: read("task").replace(/\s+/g, " "), source: sources.join("\n"), daily: read("daily"),
      save: $("e-save").checked ? "sim" : "nao", telegram: $("e-telegram").checked ? "sim" : "nao", allow: $("e-allow").checked ? "sim" : "nao", [kind]: read(kind) };
    const missing = !given.name ? "Dê um nome a ele." : !given.brain ? "Escolha quem pensa." : !given.task ? "Diga o que ele faz." : !given[kind] ? "Diga quando ele roda." : "";
    wrong.textContent = missing;
    return missing ? null : given;
  };
  const save = () => { const given = collect(); if (given) openAction(action.id, given, true); };
  const test = () => { const given = collect(); if (given) { const { name: _name, ...rest } = given; openAction("agents.try", rest, true); } };
  const others = crew.items.map((item) => item.name).filter((name) => name !== start.name);
  sheet(agent ? `Mudar ${agent.name}` : template ? template.name : "Criar um agente",
    part("1", "O que ele faz", field("name", "Nome", box("name", { type: "text", value: start.name, maxlength: 24, readonly: Boolean(agent), placeholder: "vigia", autocapitalize: "none", spellcheck: "false" }), "Letras minúsculas, números e traço."),
      field("task", "O pedido, como você falaria com uma pessoa", el("textarea", { id: "e-task", rows: 5, maxlength: 2000, text: start.task }))),
    part("2", "Quem pensa", brains.length ? null : el("p", { class: "why" }, "Nenhuma IA ligada ainda. ", el("a", { href: "#contas", text: "Entrar numa conta" })),
      field("brain", "IA principal", choice("brain", brains, start.brain, start.brain ? null : "Escolha")), field("reserve", "Reserva, se a principal falhar", choice("reserve", brains, start.reserve, "Sem reserva"), "Só entra se você escolher. Nada troca para uma IA paga sozinho.")),
    part("3", "Quando roda", radio("every", "De tempo em tempo", choice("every", options("every"), start.every)), radio("at", "Todo dia, às", box("at", { type: "time", value: start.at || "08:00" })),
      radio("event", "Quando", choice("event", options("event"), start.event || Object.keys(crew.events)[0]))),
    part("4", "O que ele lê antes de responder", tick("aparelho", "Estado deste celular", has("aparelho")), tick("memoria", "As próprias respostas, para não se repetir", has("memoria")),
      field("pagina", "Uma página da internet", box("pagina", { type: "text", value: find("pagina"), maxlength: 500, autocapitalize: "none", spellcheck: "false" })),
      crew.files.length ? field("arquivo", "Um arquivo seu", choice("arquivo", plainList(crew.files), find("arquivo"), "Nenhum")) : note(`Para ele ler um arquivo, ponha o arquivo em ${crew.folder}.`),
      (latest.server.services || []).length ? field("registro", "O registro de um serviço", choice("registro", plainList(latest.server.services.map((item) => item.name)), find("registro"), "Nenhum")) : null,
      others.length ? field("agente", "A resposta de outro agente", choice("agente", plainList(others), find("agente"), "Nenhum"), "Assim um continua o trabalho do outro.") : null),
    part("5", "Até onde vai", field("daily", "No máximo por dia", box("daily", { type: "number", min: 1, max: 96, value: start.daily })), tick("save", "Guardar cada resposta num arquivo", start.save), tick("telegram", "Me avisar no Telegram", start.telegram),
      tick("allow", "O pedido e o que ele lê podem sair deste celular, ou o modelo pode rodar aqui", Boolean(agent))),
    wrong, el("div", { class: "orders" }, press(agent ? "Salvar" : "Criar", save, "main"), press("Testar antes", test)), note("Um agente só lê e escreve texto. Ele não roda comando nem mexe no servidor."));
}

// ---- bots ---------------------------------------------------------------------------------------

function step(done, title, text, ...rest) {
  return el("li", { class: done ? "done" : null }, el("span", { class: "mark", role: "img", "aria-label": done ? "feito" : "falta", text: done ? "✓" : "○" }), el("div", {}, el("p", { class: "what", text: title }), note(text), ...rest));
}

function drawControl(now) {
  const up = now.service === "RUNNING";
  return [el("ol", { class: "steps" },
    step(now.configured, "Ligar ao seu Telegram", now.configured ? "Token guardado neste celular." : "Crie um bot com o @BotFather, no Telegram, e traga o token.", now.configured ? null : press("Ligar o bot de controle", () => connectBot("controle"), "main")),
    step(up, "Pôr no ar", up ? "De pé neste celular. Volta sozinho se cair." : "Vira serviço e responde mesmo com o computador desligado.", up || !(now.configured || now.items.length) ? null : doing("bot.serve", "Pôr no ar", {}, "main")),
    step(Boolean(now.brain), "Dar uma IA a ele", now.brain ? `${brainName(now.brain)} responde as mensagens sem barra, até ${number(now.daily)} por dia.` : "Sem IA, ele só entende os comandos, como /estado e /servicos.",
      el("div", { class: "orders" }, doing("bot.brain", now.brain ? "Trocar a IA" : "Escolher a IA"), now.brain ? doing("bot.off", "Tirar a IA", {}, "plain") : null)))];
}

function drawBots(now) {
  if (!now.items.length) return [el("p", { class: "say", text: "Nenhum ainda. Crie quantos quiser: um para tirar dúvidas, um para o grupo, um para o seu negócio." }), press("Ligar o primeiro", () => connectBot(""), "main"),
    el("div", {}, note("Jeitos prontos:"), el("p", { class: "why", text: now.styles.map((item) => item.name).join(", ") }))];
  return [el("ul", { class: "crew" }, now.items.map((item) => el("li", {},
    el("div", { class: "title" }, el("h3", { text: item.name }), status(item.enabled ? ["ok", "✓", "Atendendo"] : ["off", "–", "Pausado"])),
    el("p", { class: "meta", text: `@${item.username} · ${item.style} · ${item.brain ? brainName(item.brain) : "sem IA"}` }), quota(item.today, item.daily),
    note(item.guests.length ? `Convidados: ${item.guests.join(", ")}, até ${number(item.guest_daily)} por dia cada um` : item.invites ? "Convite esperando a pessoa" : "Só você fala com ele"),
    el("div", { class: "orders" }, doing("bot.edit", "Configurar", { name: item.name, style: item.style_id, text: item.text || "", file: item.file || "", brain: item.brain || "", reserve: item.reserve || "", daily: String(item.daily), guests: String(item.guest_daily) }), doing("bot.invite", "Convidar", { name: item.name }),
      item.guests.length ? doing("bot.dismiss", "Tirar convidados", { name: item.name }, "plain") : null, doing("bot.drop", "Apagar", { name: item.name }, "plain"))))),
  note("Os bots de IA só conversam. Nenhum deles comanda o servidor.")];
}

function connectBot(name) {
  const control = name === "controle";
  sheet(control ? "Ligar o bot de controle" : "Ligar um bot de IA",
    el("ol", { class: "steps" }, step(false, "Criar no Telegram", "Abra o @BotFather, mande /newbot e escolha um nome."), step(false, "Trazer o token", "É a linha que ele manda no fim. Ela fica só neste celular."), step(false, "Provar que é você", "Você abre o endereço que vai aparecer e toca em Iniciar.")),
    form([control ? null : { name: "name", label: "Nome dele aqui", hint: "ajudante" }, { name: "token", label: "Token", secret: true }].filter(Boolean), "Continuar", async (given) => {
      bots = { ...bots, pairing: await ask("/api/bots/connect", { name: control ? "controle" : given.name, token: given.token }) };
      waitPairing();
    }));
}

/** Espera a pessoa abrir o Telegram. Fechar a ficha não cancela: o estado fica na página. */
async function waitPairing() {
  const now = bots.pairing;
  if (now.state === "WAITING") {
    sheet(`@${now.username} encontrado`, el("p", { class: "say", text: "Abra o Telegram e toque em Iniciar. Só a sua conta vai valer." }), web(now.url) ? out(now.url, "Abrir o Telegram", "main") : null, note("Esperando você…"));
    setTimeout(async () => {
      try { bots = { status: "ok", ...(await ask("/api/bots")) }; } catch (error) { notice(error.message, true); return; }
      if ($("ficha").open || bots.pairing?.state !== "WAITING") waitPairing();
    }, 2500);
    return;
  }
  if ($("ficha").open) $("ficha").close();
  notice(now.state === "DONE" ? `@${now.username} ligado. Agora escolha a IA dele e ponha no ar.` : `O bot não ligou: ${now.detail}`, now.state !== "DONE");
  loadHub();
  refresh();
  loadActions();
}

// ---- mesh ---------------------------------------------------------------------------------------

function openJoin() {
  sheet("Juntar outro celular", el("p", { class: "say", text: "Os dois no mesmo Wi-Fi, com o Kraken aberto." }),
    el("ol", { class: "steps" },
      step(false, "Um mostra o código", "Vale uma vez e por cinco minutos.", el("div", { class: "orders" }, press("Mostrar o código aqui", showCode, "main"))),
      step(false, "O outro digita", "Ele abre Rede, Juntar outro celular, e escolhe digitar.", el("div", { class: "orders" }, press("Digitar um código aqui", typeCode)))),
    note("Quem entra não pode fazer nada até você dar permissão. Para um chegar no outro, o acesso por SSH fica ligado neste celular, só com chave e sem senha."));
}

async function showCode() {
  try { waitJoin(await ask("/api/mesh/invite", {})); } catch (error) { notice(error.message, true); }
}

function typeCode() {
  sheet("Digitar o código", note("São 24 letras e números. Maiúscula, traço e espaço não importam."),
    form([{ name: "code", label: "Código que está na tela do outro", hint: "XXXX-XXXX-XXXX-XXXX-XXXX-XXXX" }], "Entrar na rede", async (given) => waitJoin(await ask("/api/mesh/enter", given))));
}

/** A câmera só abre aqui, e fecha com a ficha. Quem lê a imagem é o próprio navegador. */
async function scanComputer() {
  const film = el("video", { class: "lens", muted: true, playsinline: true, "aria-label": "Câmera" });
  const said = note("Aponte para o QR code que está na tela do computador.");
  const send = async (given) => waitJoin(await ask("/api/mesh/scan", given));
  sheet("Conectar um computador", el("p", { class: "say", text: "No computador, abra o Kraken. Os dois na mesma rede." }), film, said,
    form([{ name: "code", label: "Sem câmera? Digite o código que está embaixo do QR", hint: "XXXX-XXXX-XXXX-XXXX-XXXX-XXXX" }], "Conectar", send));
  const give = (text) => { film.remove(); said.textContent = text; };
  if (!("BarcodeDetector" in window) || !navigator.mediaDevices) { give("Este navegador não lê QR code. Digite o código."); return; }
  let stream = null;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
    film.srcObject = stream;
    await film.play();
    const reader = new BarcodeDetector({ formats: ["qr_code"] });
    while (film.isConnected && $("ficha").open) {
      const seen = (await reader.detect(film)).map((item) => item.rawValue).find((text) => text.startsWith("KRAKEN:"));
      if (seen) { give("Li o código. Procurando o computador."); await send({ code: seen }); break; }
      await new Promise((done) => setTimeout(done, 200));
    }
  } catch (error) {
    if (film.isConnected) give(error.name === "NotAllowedError" ? "A câmera não foi liberada. Digite o código." : stream ? error.message : "Não consegui abrir a câmera. Digite o código.");
    else notice(error.message, true);
  } finally {
    stream?.getTracks().forEach((track) => track.stop());
  }
}

async function answerJoin(answer) {
  try { waitJoin(await ask("/api/mesh/answer", { answer })); } catch (error) { notice(error.message, true); }
}

const remaining = el("p", { class: "quiet" });
const JOIN = {
  WAITING: (now) => now.seeking ? ["Procurando o computador", el("p", { class: "say", text: "Ele chama este celular em alguns segundos." }), remaining, note("Deixe a janela do Kraken aberta no computador, com o mesmo código na tela."), now.detail ? el("p", { class: "why bad", role: "alert", text: now.detail }) : null] : ["Digite no outro celular", el("p", { class: "code" }, el("span", { text: now.code.slice(0, 15) }), el("span", { text: now.code.slice(15) })), remaining, note("No outro: Kraken, Rede, Juntar outro celular, Digitar um código."), now.detail ? el("p", { class: "why bad", role: "alert", text: now.detail }) : null],
  ASKED: (now) => [`${now.name} quer entrar`, el("p", { class: "say", text: now.from ? "É o celular que está na sua mão?" : "É o computador que está na sua frente?" }), note(now.from ? `Endereço ${now.from}.` : "Com o painel, ele manda neste servidor inteiro. Dá para tirar aqui a qualquer hora."), now.returning ? el("p", { class: "why bad", text: "Você já tirou este aparelho da rede antes." }) : null,
    el("div", { class: "orders" }, now.from ? null : press("Sim, e abrir o painel nele", () => answerJoin("panel"), "main"), press(now.from ? "Sim, pode entrar" : "Só entrar", () => answerJoin("yes"), now.from ? "main" : ""), press("Não", () => answerJoin("no")))],
  JOINING: (now) => ["Juntando", el("p", { class: "say", text: now.name ? `Testando a conexão com ${now.name}.` : "Agora aceite este celular na tela do outro." }), note("Pode levar um minuto.")],
};

let joining = 0;

/** Uma espera por vez. Fechar a ficha com o código na tela fecha o convite. */
async function waitJoin(first) {
  const turn = ++joining;
  let now = first, shown = "";
  while (turn === joining && JOIN[now.state]) {
    const look = [now.state, now.name, now.code, now.detail].join("|");
    if (look !== shown) { sheet(...JOIN[now.state](now)); shown = look; }
    if (known(now.seconds)) remaining.textContent = `Vale por mais ${span(now.seconds)}.`;
    await new Promise((done) => setTimeout(done, 1500));
    if (turn !== joining) return;
    if (!$("ficha").open && now.state !== "JOINING") {
      joining += 1;
      try { await ask("/api/mesh/answer", { answer: now.state === "ASKED" ? "no" : "close" }); } catch { /* já tinha fechado */ }
      return;
    }
    try { now = await ask("/api/mesh/join"); } catch (error) { notice(error.message, true); return; }
  }
  if (turn !== joining) return;
  if ($("ficha").open) $("ficha").close();
  const good = now.state === "JOINED";
  notice(good ? `${now.name} entrou na rede.${now.detail ? ` Atenção: ${now.detail}` : " A conexão funcionou."}` : now.state === "DENIED" ? "Recusado. Nada mudou." : now.detail || "O convite fechou. Nada mudou.", !good || Boolean(now.detail));
  refresh();
  loadActions();
}

function drawFleet(mesh, node, helpers) {
  const active = mesh.peers.filter((peer) => peer.state === "AUTHORIZED");
  const total = helpers.reduce((sum, item) => sum + (item.models?.length || 0), 0);
  return [visiting ? note("Você está neste celular pelo computador. Quem entra na rede e o que cada um pode, só na tela dele.") : null, el("p", { class: "say", text: active.length ? `${plural(active.length + 1, "aparelho", "aparelhos")} trabalhando juntos.` : "Só este aparelho, por enquanto." }),
    el("div", { class: "orders" }, visiting ? null : press("Conectar um computador", scanComputer, "main"), visiting ? null : press("Juntar outro celular", openJoin), active.length ? doing("node.fleet", "Ver o que cada um tem no ar") : null),
    mesh.node_id ? tiles([["Identidade", mesh.node_id], ["Memória daqui", known(node.mem_total_mb) ? size(node.mem_total_mb) : null, "cada um usa a sua"], ["Espaço livre", known(node.disk_free_mb) ? size(node.disk_free_mb) : null], ["Emprestando IA", number(helpers.length), total ? plural(total, "modelo", "modelos") : "nenhum outro aparelho"]]) : null,
    mesh.node_id && !visiting ? el("details", { "data-key": "juntar" }, el("summary", { id: "h-juntar", text: "Sem o mesmo Wi-Fi, ou pelo terminal" }), el("ol", { class: "steps" },
      step(false, "Mostre o cartão aqui", "Um código para copiar, com uma conferência de 16 letras.", doing("node.card", "Mostrar o cartão deste")),
      step(false, "Leia no outro", "No Termux dele, com o código e a conferência que você vê nesta tela:", copyable("ryx node join CARTÃO --check CONFERÊNCIA --apply --yes")),
      step(false, "Faça o caminho de volta", "Mostre o cartão dele e leia aqui."))) : null];
}

const GRANT = { painel: "abrir o painel daqui e mandar em tudo", servicos: "comandar serviços daqui", responder: "responder perguntas daqui com a IA dele", apresentar: "trazer os computadores dele, já com o painel aberto" };

function drawPeers(mesh, helpers) {
  const line = (name, value) => [el("dt", { text: name }), el("dd", {}, value)];
  const cards = mesh.peers.map((peer) => {
    const active = peer.state === "AUTHORIZED";
    const help = helpers.find((item) => item.peer === peer.id);
    const has = Object.fromEntries(Object.keys(GRANT).map((kind) => [kind, peer.powers.includes(kind)]));
    const rest = peer.grants.filter((name) => !GRANT[name]);
    const toggle = (kind) => el("li", {}, el("span", { text: `Pode ${GRANT[kind]}` }),
      el("button", { type: "button", role: "switch", "aria-checked": String(has[kind]), "aria-label": `Pode ${GRANT[kind]}`, text: has[kind] ? "Sim" : "Não", on: () => openAction(has[kind] ? "node.deny" : "node.grant", { peer: peer.id, kind }, true) }));
    return el("li", {}, el("p", { class: "what", text: peer.name }),
      active ? status(PRESENCE[peer.presence] || ["unknown", "?", "presença desconhecida"]) : status(["off", "–", "Fora da rede, sem acesso"]),
      active ? (peer.enters ? visiting ? null : el("ul", { class: "powers" }, Object.keys(GRANT).map(toggle)) : note("Este celular chama ele; ele não entra aqui.")) : null,
      active ? el("dl", {}, rest.length ? line("Também pode", rest.map((name) => `rodar ${name}`).join(", ")) : null, help ? line("Empresta", help.models.join(", ") || "IA") : null,
        peer.via ? line("Veio por", mesh.peers.find((item) => item.id === peer.via)?.name || peer.via) : null, line("Endereço", peer.address || "só chama"), line("Respondeu", known(peer.seen_seconds_ago) ? `há ${span(peer.seen_seconds_ago)}` : "nunca"), line("Id", el("code", { text: peer.id }))) : null,
      active ? el("div", { class: "orders" }, peer.address ? doing("node.service", "Comandar serviço", { peer: peer.id }) : null, peer.address ? doing("node.diag", "Testar conexão", { peer: peer.id }) : null, peer.enters && !visiting ? doing("node.grant", "Outra permissão", { peer: peer.id }) : null, visiting ? null : doing("node.revoke", "Tirar da rede", { peer: peer.id }, "plain")) : null);
  });
  return [drawWaiting(mesh.waiting), cards.length ? el("ul", { class: "peers" }, cards) : empty("Nenhum outro aparelho ainda.")];
}

// ---- app ----------------------------------------------------------------------------------------

const drawApp = () => [el("p", { class: "quiet", text: "Deixe o painel sempre no ar, entre uma vez pelo Termux e ponha o ícone na tela inicial. Depois é só tocar nele." }),
  el("ol", { class: "steps" },
    step(false, "Deixar no ar", "O painel vira serviço deste celular.", doing("app.install", "Deixar no ar", {}, "main")),
    step(false, "Entrar pela primeira vez", "Rode no Termux: ele abre o navegador já dentro.", copyable("ryx app open --browser")),
    step(false, "Pôr na tela inicial", "No Chrome, toque em Instalar o app, ou no menu e em Adicionar à tela inicial."))];

// ---- pintura e leitura --------------------------------------------------------------------------

function paintFiles() {
  if (!shelves) return;
  const open = shelves.status === "ok" ? shelves.shelves : [];
  $("estantes").replaceChildren(...open.map((item) => el("button", { type: "button", "aria-pressed": String(item.id === where.shelf), title: item.about, text: item.title, on: () => goFolder(item.id, "") })));
  const parts = where.path ? where.path.split("/") : [];
  const title = open.find((item) => item.id === where.shelf)?.title || "";
  $("trilha").replaceChildren(press(title, () => goFolder(where.shelf, ""), "plain"), ...parts.map((name, at) => press(`/ ${name}`, () => goFolder(where.shelf, parts.slice(0, at + 1).join("/")), "plain")));
  for (const id of ["nova-pasta", "novo-texto", "enviar-arquivo"]) $(id).disabled = !folder?.writable;
  draw("arquivos", [shelves.status === "ok" ? folder || { status: "none" } : shelves, shelves.limits || {}], drawFiles);
  draw("lixeira", [shelves], (now) => drawTrash(now.trash));
}

function paintHub() {
  if (shop) {
    draw("atualizar", [{ ready: Boolean(shop.ready), auto: shop.auto, ...(updates || {}) }], drawUpdates);
    draw("conjuntos", [shop.status === "ok" ? shop : { kits: [] }], drawKits);
    draw("loja", [shop, { category, sought }], drawShop);
  }
  draw("achados", [packages || {}], drawPackages);
  if (crew) { draw("agentes", [crew], drawCrew); draw("modelos", [crew], drawTemplates); }
  if (keyring) { draw("contas", [keyring], drawAccounts); draw("entrar", [keyring], drawProviders); }
  if (keyring && crew) draw("programas", [crew, keyring], drawTools);
  if (bots) { draw("telegram", [bots], drawControl); draw("bots", [bots], drawBots); }
  if (works) { draw("projetos", [works], drawProjects); draw("baixados", [works.status === "ok" ? { status: "ok", items: works.clones } : works], (now) => drawClones(now.items)); }
  draw("achados-git", [gits || {}], drawGits);
  if (measures) draw("dia", [measures], drawDay);
  paintFiles();
}

async function fetched(path, keep) {
  try { keep({ status: "ok", ...(await ask(path)) }); } catch (error) { keep({ status: "error", detail: error.message }); }
}

const READS = {
  inicio: () => [fetched("/api/history", (found) => { measures = found; })],
  loja: () => [fetched("/api/store", (found) => { shop = found; if (found.ready && (!packages || !packages.page)) readPackages(); })],
  contas: () => [fetched("/api/accounts", (found) => { keyring = found; }), fetched("/api/agents", (found) => { crew = found; })],
  agentes: () => [fetched("/api/agents", (found) => { crew = found; })],
  bots: () => [fetched("/api/bots", (found) => { bots = found; })],
  projetos: () => [fetched("/api/projects", (found) => { works = found; })],
  arquivos: () => [fetched("/api/files", (found) => { shelves = found; })],
};

/** Só busca o que a seção aberta mostra. */
async function loadHub() {
  const name = viewName();
  if (!READS[name] || !latest) return;
  await Promise.all(READS[name]());
  paintHub();
  if (name === "arquivos" && shelves.status === "ok") {
    if (!where.shelf) where.shelf = shelves.shelves[0]?.id || "";
    await loadFolder();
  }
  if (name === "loja" && shop.ready && !updates) {
    updates = {};
    try { updates = await ask("/api/store/updates"); } catch (error) { updates = { error: error.message }; }
    paintHub();
  }
}

function paint() {
  const { health, node, tasks, mesh, server } = latest;
  const named = { names: Object.fromEntries((mesh.peers || []).map((peer) => [peer.id, peer.name])) };
  const machine = server.status === "ok" ? server : { disk_total_mb: null, load_percent: null };
  const phone = latest.phone.status === "ok" ? latest.phone : { checks: [] };
  const measured = node.status === "ok" ? node : {};
  const helpers = latest.hub.helpers || [];
  $("t-inicio").textContent = serverTitle(server);
  $("aparelho").textContent = [phone.name, phone.android ? `Android ${phone.android}` : null, phone.chip].filter(Boolean).join(" · ");
  draw("servidor", [server], drawServer);
  draw("consumo", [node, machine], drawUse);
  draw("mapa", [swarm()], drawMap);
  draw("noar", [server], drawAfloat);
  draw("servicos", [server], drawServices);
  draw("garantias", [server, phone], drawGuarantees);
  draw("guarda", [server], drawGuard);
  draw("acontecimentos", [server], (now) => drawEvents(now, true));
  draw("diario", [server], (now) => drawEvents(now, false));
  draw("resumo", [health], drawSummary);
  draw("recentes", [tasks, named], drawRecent);
  draw("tarefas", [tasks, named, { state: filter }], drawTasks);
  draw("saida", [latest.outbox, named], drawOutbox);
  draw("frota", [mesh, measured, helpers], drawFleet);
  draw("pares", [mesh, helpers], drawPeers);
  if (!chosen) chosen = ((latest.ai.adapters || []).find((item) => item.chosen) || {}).name || "";
  draw("ia", [latest.ai, { chosen }], drawAi);
  draw("backups", [latest.backups], drawBackups);
  paintTalk();
  draw("checagens", [health], drawChecks);
  draw("capacidades", [health], drawCapabilities);
  draw("limites", [latest.policy], drawPolicy);
  draw("rotinas", [latest.routines], drawRoutines);
  draw("modulos", [latest.modules], drawModules);
  draw("plataforma", [latest.platform], drawPlatform);
  draw("efeitos", [latest.gates], drawGates);
  draw("app", [], drawApp);
  paintLog();
  const falling = (server.services || []).filter((item) => item.state === "FAILING").length;
  badge("n-servicos", falling, "bad", plural(falling, "serviço caindo", "serviços caindo"));
  const waiting = (mesh.waiting || []).length;
  badge("n-mesh", waiting, "warn", plural(waiting, "decisão esperando você", "decisões esperando você"));
  const wrong = (health.checks || []).filter((check) => check.status !== "ok");
  badge("n-sistema", wrong.length, wrong.some((check) => check.status === "fail") ? "bad" : "warn", plural(wrong.length, "aviso", "avisos"));
}

const viewName = () => { const name = location.hash.slice(1); return OLD[name] || (VIEWS.includes(name) ? name : "inicio"); };

/** A página fica no endereço: recarregar e o botão de voltar funcionam. */
function route() {
  const name = viewName();
  for (const view of VIEWS) $(`v-${view}`).hidden = view !== name;
  const group = Object.keys(GROUPS).find((id) => GROUPS[id].includes(name)) || "inicio";
  for (const bar of document.querySelectorAll(".parts")) bar.hidden = bar.id !== `p-${group}`;
  for (const link of document.querySelectorAll(".tabs a, .parts a")) {
    if (link.dataset.group === group || link.hash === `#${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.querySelector(".parts:not([hidden]) [aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" });
  window.scrollTo(0, 0);
  if ($("ficha").open) $("ficha").close();
  if (name === "processos") paintPulse();
  if (latest && name === "registro") paintLog();
  loadHub();
}

// ---- partida ------------------------------------------------------------------------------------

$("atualizar").addEventListener("click", () => { updates = null; refresh(true); });
$("voltar").addEventListener("click", () => $("confirma").close());
$("confirmar").addEventListener("click", confirmPending);
$("confirma").addEventListener("close", () => { pending = null; });
$("buscar").addEventListener("click", openSearch);
$("comandos").addEventListener("click", openSearch);
$("termo").addEventListener("input", paintSearch);
$("busca").addEventListener("keydown", searchKeys);
$("busca").addEventListener("click", (event) => { if (event.target === $("busca")) $("busca").close(); });
$("achar").addEventListener("input", () => { needle = $("achar").value.trim(); if (latest) paintLog(); });
document.addEventListener("keydown", (event) => {
  const quick = event.key === "k" && (event.ctrlKey || event.metaKey);
  if (!quick && (event.key !== "/" || event.ctrlKey || event.altKey || event.metaKey || event.target.closest("input, textarea, select"))) return;
  if (document.querySelector("dialog[open]")) return;
  event.preventDefault();
  openSearch();
});
$("achar-app").addEventListener("input", searchShop);
$("achar-git").addEventListener("submit", searchGit);
window.addEventListener("beforeinstallprompt", (event) => { event.preventDefault(); installer = event; $("instalar").hidden = false; });
window.addEventListener("appinstalled", () => { installer = null; $("instalar").hidden = true; });
$("instalar").addEventListener("click", () => { installer?.prompt(); installer = null; $("instalar").hidden = true; });
$("achar-acao").addEventListener("input", () => { wanted = $("achar-acao").value; paintActions(); });
$("corpo-acao").addEventListener("submit", submitAction);
$("parar").addEventListener("click", stopJob);
$("fechar").addEventListener("click", () => $("acao").close());
$("fechar-ficha").addEventListener("click", () => $("ficha").close());
$("ficha").addEventListener("close", () => $("corpo-ficha").replaceChildren()); // chave digitada não fica na página
$("novo-bot").addEventListener("click", () => connectBot(""));
$("rodando").addEventListener("click", () => { const busy = jobs.find((job) => job.state === "RUNNING"); if (busy) openJob(busy); });
$("pergunta").addEventListener("submit", send);
$("texto").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) send(event);
});
$("limpar").addEventListener("click", async () => {
  try { talk = await ask("/api/chat/clear", {}); } catch (error) { notice(error.message, true); }
  paintTalk();
});
$("arquivo").addEventListener("change", chooseBackground);
$("sem-fundo").addEventListener("click", dropBackground);
$("enviar-arquivo").addEventListener("change", () => { const list = [...$("enviar-arquivo").files]; $("enviar-arquivo").value = ""; sendFiles(list); });
$("nova-pasta").addEventListener("click", () => sheet("Nova pasta", form([{ name: "name", label: "Nome", hint: "fotos" }], "Criar", async ({ name }) => { await change("/api/files/make", { path: inside(name) }, "Pasta criada."); $("ficha").close(); })));
$("novo-texto").addEventListener("click", () => editText(""));
for (const kind of ["dragover", "dragleave", "drop"]) {
  $("solta").addEventListener(kind, (event) => {
    event.preventDefault();
    $("solta").classList.toggle("over", kind === "dragover");
    if (kind === "drop") sendFiles([...event.dataTransfer.files]);
  });
}
for (const button of document.querySelectorAll("[data-do]")) button.addEventListener("click", () => (button.dataset.do === "agents.create" ? studio(null) : openAction(button.dataset.do)));
window.addEventListener("hashchange", route);
const idle = () => { if (!document.hidden && !document.querySelector("dialog[open]")) refresh(); };
document.addEventListener("visibilitychange", () => { idle(); if (!document.hidden) beat(); });
setInterval(idle, REFRESH_MS);
setInterval(() => { if (!document.hidden) beat(); }, PULSE_MS);
route();
paintBackground();
beat();
refresh().then(() => { loadActions(); loadJobs(); watchTalk(); });
