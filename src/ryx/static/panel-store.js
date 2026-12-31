"use strict";
// A loja: vitrine, busca, ficha do app, conjuntos, fontes e atualização.
// Roda depois do panel.js e antes do panel-hub.js, que guarda o estado e dá a partida.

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
