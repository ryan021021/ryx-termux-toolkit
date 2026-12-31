"use strict";
// Contas de IA, agentes e bots.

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
