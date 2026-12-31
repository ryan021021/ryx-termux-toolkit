"use strict";
// Registro, sistema, imagem de fundo e a busca.

// ---- imagem de fundo ----------------------------------------------------------------------------

function paintBackground() {
  const image = $("fundo");
  image.onload = () => { image.hidden = false; };
  image.onerror = () => { image.hidden = true; };
  image.src = `/fundo?v=${Date.now()}`;
}

/** Reduz antes de mandar: foto grande gastaria memória do celular a cada abertura. */
async function chooseBackground() {
  const [file] = $("arquivo").files;
  $("arquivo").value = "";
  if (!file) return;
  try {
    const picture = await createImageBitmap(file);
    const scale = Math.min(1, 2560 / Math.max(picture.width, picture.height));
    const canvas = el("canvas", { width: Math.round(picture.width * scale), height: Math.round(picture.height * scale) });
    canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
    const small = await new Promise((done) => { canvas.toBlob(done, "image/webp", 0.84); });
    await ask("/api/background", small);
    paintBackground();
    notice("Imagem de fundo trocada.");
  } catch (error) {
    notice(error instanceof PanelError ? error.message : "Não consegui ler essa imagem.", true);
  }
}

async function dropBackground() {
  try {
    await ask("/api/background/clear", {});
    paintBackground();
    notice("O Kraken voltou ao fundo.");
  } catch (error) {
    notice(error.message, true);
  }
}

// ---- sistema ------------------------------------------------------------------------------------

function drawChecks(health) {
  const weight = { fail: 0, warn: 1, ok: 3 };
  const sorted = [...health.checks].sort((a, b) => (weight[a.status] ?? 2) - (weight[b.status] ?? 2));
  return [el("p", { class: "quiet small" }, "Medidas ", when(health.measured_at)), lines(sorted.map((check) => el("li", {},
    el("span", { class: "what", text: check.name }),
    el("div", { class: "meta" }, el("p", { class: check.status === "ok" ? null : "why", text: check.detail }),
      check.fix && check.status !== "ok" ? el("p", { text: check.fix }) : null),
    status(CHECK[check.status] || UNKNOWN))))];
}

const drawCapabilities = (health) => [lines(health.capabilities.map((item) => el("li", {},
  el("span", { class: "what", text: CAPABILITY_NAME[item.id] || item.id }),
  el("p", { class: "meta", text: item.evidence }),
  status(item.stale ? UNKNOWN : CAPABILITY[item.state] || UNKNOWN))))];

function tiles(items) {
  return el("dl", { class: "facts" }, items.map(([name, value, note]) => el("div", {}, el("dt", { text: name }),
    el("dd", { class: known(value) ? null : "unknown", text: known(value) ? value : "desconhecido" }),
    note ? el("dd", { class: "meta", text: note }) : null)));
}

const money = (value) => value.toLocaleString("pt-BR", { style: "currency", currency: "USD", maximumFractionDigits: 4 });

function drawPolicy(policy) {
  const { limits } = policy;
  const mobile = policy.mobile === false ? "não vale aqui: aparelho fixo" : "fora da tomada";
  const small = policy.tightened === null ? " Memória total desconhecida: o aperto para pouca memória não foi aplicado."
    : policy.tightened ? " Apertados porque este aparelho tem pouca memória." : "";
  return [el("p", { class: "quiet small", text: `Limites do perfil para tarefa que vem de outro nó ou do agendador.${small}` }),
    tiles([
      ["Perfil", FACT_PROFILE[policy.profile]],
      ["Tarefa pesada", limits.heavy ? "Aceita" : "Não aceita"],
      ["Tarefas abertas", `Até ${number(limits.max_open_tasks)}`],
      ["Memória reservada", size(limits.reserve_memory_mb), "livre além da tarefa"],
      ["Bateria mínima", `${limits.min_battery_percent}%`, mobile],
      ["Temperatura máxima", `${number(limits.max_temperature_c, 1)} °C`, policy.mobile === false ? mobile : "da bateria"],
      ["Teto de gasto da IA", money(policy.ai_max_usd),
        !policy.ai_enabled ? "módulo ai desligado" : policy.ai_max_usd > 0 ? "por pergunta, no claude" : "adaptador claude desligado"],
    ]),
    el("p", { class: "meta" }, "Para mudar, edite o config.toml. A pasta aparece em ", command("ryx info"))];
}

const yesNo = (value) => (value ? "sim" : "não");
const lasting = (seconds) => (seconds % 60 ? `${number(seconds)} s` : `${number(seconds / 60)} min`);

function drawRoutines(routines) {
  return [el("ul", { class: "rows routines" }, routines.items.map((item) => {
    const look = !item.enabled ? ["off", "–", "Desligada"] : item.refusal ? ["warn", "!", "Não roda agora"] : ["ok", "✓", "Ligada"];
    const rule = (name, value) => el("div", {}, el("dt", { text: name }), el("dd", { text: value }));
    return el("li", {}, el("p", { class: "what", text: item.name }), status(look),
      el("p", { class: "meta", text: `${item.summary}${item.uses_network ? "" : " · não usa rede"}` }),
      item.enabled && item.refusal ? el("p", { class: "why", text: item.refusal }) : null,
      el("dl", {},
        rule("Tentativas", number(item.max_attempts)),
        rule("Tempo máximo", lasting(item.max_runtime_seconds)),
        rule("Pausa", item.cooldown_seconds ? lasting(item.cooldown_seconds) : "nenhuma"),
        rule("Exige tomada", yesNo(item.require_charging)),
        rule("Dados móveis", item.allow_cellular_data ? "permite" : "não permite"),
        rule("Exige confirmação", item.needs_yes ? "sim, com --yes" : "não")));
  }))];
}

function drawModules(modules) {
  const group = (look, items) => (items.length
    ? el("li", {}, status(look), el("p", { class: "why", text: items.map((item) => item.name).join(", ") })) : null);
  const on = modules.items.filter((item) => item.enabled);
  const off = modules.items.filter((item) => !item.enabled);
  return [el("ul", { class: "rows" }, group(["off", "–", plural(off.length, "desligado", "desligados")], off), group(["ok", "✓", plural(on.length, "ligado", "ligados")], on)),
    el("details", { "data-key": "modulos" }, el("summary", { id: "h-modulos", text: "O que cada um faz" }),
      lines(modules.items.map((item) => el("li", {}, el("span", { class: "what", text: item.name }), el("p", { class: "meta", text: item.summary }),
        status(item.enabled ? ["ok", "✓", "Ligado"] : ["off", "–", "Desligado"])))))];
}

function drawPlatform(info) {
  const android = info.is_termux ? [
    ["Android", info.android_release, known(info.android_sdk) ? `API ${info.android_sdk}` : "API desconhecida"],
  ] : [];
  return [el("p", { class: "quiet small", text: "Detectado neste aparelho quando o painel abriu. Não quer dizer que esta plataforma foi testada." }),
    tiles([["Sistema", info.system], ["Arquitetura", info.machine], ["Python", info.python, `mínimo ${info.min_python}`],
      ["Termux", info.is_termux ? "Sim" : "Não", info.is_termux ? (known(info.termux_version) ? `versão ${info.termux_version}` : "versão desconhecida") : null], ...android])];
}

const drawGates = (gates) => [lines(gates.items.map((item) => el("li", {}, el("span", { class: "what", text: item.name }),
  el("p", { class: "meta", text: item.detail }),
  status(!item.enabled ? ["off", "–", "Módulo desligado"] : !known(item.ok) ? UNKNOWN : item.ok ? ["ok", "✓", "Liberado"] : ["off", "–", "Bloqueado"]))))];

const LOG_LINE = /^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\S* ([A-Z]+) (.*)$/;
const SERVICE_LINE = /^(\d{4}-\d\d-\d\d)_(\d\d:\d\d:\d\d)\S* ?(.*)$/; // hora do svlogd, em UTC
const LOG_TONE = { WARNING: "warn", ERROR: "bad", CRITICAL: "bad" };

function logRow(line, service) {
  if (service) {
    const [, day, hour, message] = SERVICE_LINE.exec(line) || [];
    return day ? el("li", { class: "two" }, when(`${day}T${hour}Z`, true), el("span", { text: message })) : el("li", {}, el("span", { class: "full", text: line }));
  }
  const [, at, level, message] = LOG_LINE.exec(line) || [];
  return at
    ? el("li", {}, el("span", { class: "quiet", text: at }), el("span", { class: LOG_TONE[level] || "quiet", text: level }), el("span", { text: message }))
    : el("li", {}, el("span", { class: "full", text: line }));
}

function drawLog(log, from) {
  if (!log.exists) return [from.name ? empty(`${from.name} ainda não gravou nada.`) : empty("Sem registro em arquivo. Para gravar, rode os comandos com:", "RYX_LOG_FILE=1")];
  if (!log.lines.length) return [empty("O registro está vazio.")];
  const wanted = from.needle.toLowerCase();
  const rows = [...log.lines].reverse().filter((line) => line.toLowerCase().includes(wanted)).map((line) => logRow(line, from.name));
  if (!rows.length) return [empty(`Nenhuma das ${number(log.lines.length)} linhas tem “${from.needle}”.`)];
  const count = wanted ? `${number(rows.length)} de ${plural(log.lines.length, "linha", "linhas")}` : `Últimas ${plural(rows.length, "linha", "linhas")}`;
  return [el("p", { class: "quiet small", text: `${count}, a mais nova primeiro.` }), el("ul", { class: "log" }, rows)];
}

function openLog(name) {
  source = name;
  if (location.hash === "#registro") paintLog();
  else location.hash = "registro";
}

async function paintLog() {
  const names = (latest.server.services || []).map((item) => item.name);
  if (source && !names.includes(source)) source = "";
  $("fontes").replaceChildren(...["", ...names].map((name) =>
    el("button", { type: "button", id: `l-${name || "ryx"}`, "aria-pressed": String(name === source), text: name || "ryx", on: () => { source = name; paintLog().then(() => $(`l-${name || "ryx"}`)?.focus()); } })));
  if (!source) return draw("registro", [latest.log, { name: "", needle }], drawLog);
  if ($("v-registro").hidden) return undefined;
  const asked = source;
  let found;
  try {
    found = { status: "ok", ...(await ask(`/api/server/log?name=${encodeURIComponent(asked)}`)) };
  } catch (error) {
    found = { status: "error", detail: error.message };
  }
  return asked === source ? draw("registro", [found, { name: asked, needle }], drawLog) : undefined;
}

/** `offline`: o aviso some sozinho quando o painel volta a responder. */
function notice(text, bad, offline) {
  const box = $("aviso");
  box.dataset.offline = offline ? "1" : "";
  box.classList.toggle("bad", Boolean(bad));
  if (box.textContent !== text) box.textContent = text;
}

class PanelError extends Error {}

async function ask(path, body) {
  const options = { cache: "no-store", credentials: "same-origin" };
  if (body) {
    options.method = "POST";
    const image = body instanceof Blob;
    options.headers = { "Content-Type": image ? body.type : "application/json", "X-Ryx-CSRF": csrf };
    options.body = image ? body : JSON.stringify(body);
  }
  let reply;
  let data;
  try {
    reply = await fetch(path, options);
    data = await reply.json();
  } catch {
    throw new PanelError("O painel não respondeu. Se ele foi desligado, rode ryx panel de novo e abra o novo endereço.");
  }
  if (!reply.ok) throw new PanelError(data.error || "O painel recusou o pedido.");
  return data;
}

function badge(id, count, tone, label) {
  $(id).className = `badge ${tone}`;
  $(id).replaceChildren(...(count ? [document.createTextNode(count > 99 ? "99+" : count)] : []));
  if (count) $(id).setAttribute("aria-label", `, ${label}`);
}

function paintPulse() {
  if (!pulse) return;
  const last = pulses[pulses.length - 1];
  draw("vivo", [{ ...last, free: pulse.memory_free_mb, total: pulse.memory_total_mb, only: pulse.only_termux }], drawLive);
  for (const box of document.querySelectorAll("[data-uses]")) box.textContent = using(box.dataset.uses);
  const { processes, process_count, only_termux } = pulse;
  draw("topo", [{ processes, process_count, only_termux }], (now) => drawProcesses(now, false));
  if (!$("v-processos").hidden) draw("processos", [{ processes, process_count, only_termux }], (now) => drawProcesses(now, true));
}

const point = (item) => ({ at: Date.parse(item.at), memory: known(item.memory_free_mb) && item.memory_total_mb ? 100 - (100 * item.memory_free_mb) / item.memory_total_mb : null, cpu: item.cpu_percent });

/** Medida curta, de poucos em poucos segundos. Ao abrir, traz o que o painel já tinha guardado. */
async function beat() {
  try {
    pulse = await ask(pulses.length ? "/api/pulse" : "/api/pulse?history=1");
  } catch {
    return; // quem avisa que o painel caiu é a leitura principal
  }
  for (const item of pulse.history || [pulse]) {
    const next = point(item);
    if (!pulses.length || next.at > pulses[pulses.length - 1].at) pulses.push(next);
  }
  while (pulses.length > PULSES) pulses.shift();
  paintPulse();
}

function show(state) {
  csrf = state.csrf;
  visiting = state.visiting === true;
  latest = state;
  paint();
  for (const item of document.querySelectorAll("time[data-relative]")) item.textContent = relative(new Date(item.dateTime));
  $("versao").textContent = `ryx ${state.version}`;
  lastSeen = new Date();
  $("medido").textContent = `Lido às ${lastSeen.toLocaleTimeString("pt-BR")}`;
}

// ---- busca --------------------------------------------------------------------------------------

const plain = (text) => text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

/** Página, ação e serviço abrem; comando só é copiado. */
function targets() {
  const apps = (shop?.items || []).map((item) => ({ title: item.name, about: `App da loja: ${item.about}`, go: () => openApp(item.id) }));
  const pages = PAGES.map(([id, title]) => ({ title, about: "Página", go: () => { location.hash = id; } }));
  const items = (latest?.server.services || []).map((item) => ({ title: item.name, about: `Registro do serviço, ${(SERVICE[item.state] || UNKNOWN)[2].toLowerCase()}`, go: () => openLog(item.name) }));
  const acts = (catalog?.items || []).map((item) => ({ title: item.title, about: item.about, go: () => openAction(item.id) }));
  return [...pages, ...acts, ...items, ...apps, ...(commands || []).map((item) => ({ title: item.command, about: item.help || "", copy: true }))];
}

function paintSearch() {
  const words = plain($("termo").value).split(/\s+/).filter(Boolean);
  const found = targets().filter((item) => words.every((word) => plain(`${item.title} ${item.about}`).includes(word)));
  $("achados").replaceChildren(...found.slice(0, FOUND).map((item) => {
    const about = el("span", { class: "meta", text: item.about });
    return el("li", {}, el("button", { type: "button", on: async (event) => {
      if (!item.copy) { $("busca").close(); item.go(); return; }
      try {
        await copyText(item.title, event.currentTarget);
        about.textContent = "Copiado. Cole no terminal.";
      } catch {
        about.textContent = "Não deu para copiar: selecione o texto.";
      }
    } }, item.copy ? command(item.title) : el("span", { class: "what", text: item.title }), about));
  }));
  if (!found.length) $("achados").replaceChildren(el("li", { class: "quiet", text: "Nada com esse nome." }));
}

async function openSearch() {
  $("termo").value = "";
  $("busca").showModal();
  paintSearch();
  if (!catalog) loadActions().then(paintSearch);
  if (commands) return;
  try {
    commands = (await ask("/api/commands")).items;
    paintSearch();
  } catch (error) {
    $("dica").textContent = `Os comandos não vieram: ${error.message}`;
  }
}

/** Setas andam pela lista; Enter no campo abre o primeiro achado. */
function searchKeys(event) {
  const buttons = [$("termo"), ...$("achados").querySelectorAll("button")];
  const at = buttons.indexOf(document.activeElement);
  const next = { ArrowDown: at + 1, ArrowUp: at - 1 }[event.key];
  if (next !== undefined && at >= 0) {
    event.preventDefault();
    buttons[Math.min(buttons.length - 1, Math.max(0, next))].focus();
  } else if (event.key === "Enter" && at === 0) {
    event.preventDefault();
    buttons[1]?.click();
  }
}

async function refresh(byHand) {
  if (loading) return;
  loading = true;
  $("atualizar").disabled = !lastSeen;
  $("conteudo").setAttribute("aria-busy", "true");
  try {
    const state = await ask("/api/state");
    show(state);
    loadHub();
    if (state.renewing) setTimeout(refresh, RENEW_MS);
    if (byHand || $("aviso").dataset.offline) notice("");
  } catch (error) {
    if (!(error instanceof PanelError)) throw error;
    if (lastSeen) {
      notice(`${error.message} O que está na tela é das ${lastSeen.toLocaleTimeString("pt-BR")} e pode ter mudado.`, true, true);
    } else {
      notice(error.message, true, true);
      $("t-inicio").textContent = "Estado do servidor desconhecido";
      $("medido").textContent = "Nada lido ainda";
      for (const body of document.querySelectorAll("[data-body]")) body.replaceChildren(el("p", { class: "quiet", text: "Sem dados." }));
    }
  } finally {
    loading = false;
    $("atualizar").disabled = false;
    $("conteudo").setAttribute("aria-busy", "false");
  }
}

/** Simula, mostra o efeito e só libera o botão com o plano na mão. */
async function confirmOrder({ path, body, title, button, danger, describe, command: same, done, focus }) {
  pending = null;
  $("t-confirma").textContent = title;
  $("confirmar").textContent = button;
  $("confirmar").className = danger ? "danger" : "main";
  $("confirmar").disabled = true;
  $("simulacao").replaceChildren(el("p", { class: "quiet", text: "Simulando…" }));
  $("confirma").showModal();
  $("voltar").focus();
  try {
    const plan = await ask(path, body);
    pending = { path, body: { ...body, plan: plan.plan }, done, focus };
    $("simulacao").replaceChildren(...describe(plan).filter(Boolean), el("p", { class: "meta" }, "O mesmo que ", command(same)));
    $("confirmar").disabled = false;
  } catch (error) {
    $("simulacao").replaceChildren(el("p", { class: "why", text: `Não dá para fazer: ${error.message}` }));
  }
}

const simulate = (task) => confirmOrder({
  path: "/api/tasks/cancel", body: { id: task.id }, title: "Cancelar esta tarefa?", button: "Cancelar a tarefa", danger: true,
  command: `ryx tasks cancel ${task.id} --apply`, done: `Tarefa ${task.id} cancelada.`, focus: `h-${task.id}`,
  describe: () => [el("p", {}, el("strong", { text: `${task.kind} ${task.input}` })),
    el("p", { text: "Ela sai da fila e não roda mais. O registro continua na lista. Não dá para desfazer; para rodar, crie outra." })],
});

const orderService = (item, action) => confirmOrder({
  path: "/api/server/action", body: { name: item.name, action }, title: `${ORDER[action].title} ${item.name}`, button: ORDER[action].button, danger: ORDER[action].danger,
  command: `ryx server ${action} ${item.name} --apply --yes`, done: `${item.name}: ${ORDER[action].done}.`, focus: `s-${item.name}-auto`,
  describe: (plan) => [plan.warning ? el("p", { class: "why", text: `Atenção: ${plan.warning}.` })
    : el("p", { text: action === "enable" ? "Ele sobe toda vez que o supervisor ligar." : action === "restart" ? "Ele para e volta em seguida." : action === "stop" ? "Ele para agora e só volta quando você ligar." : "Dá para desfazer aqui mesmo." })],
});

async function confirmPending() {
  if (!pending) return;
  const request = pending;
  const label = $("confirmar").textContent;
  pending = null;
  $("confirmar").disabled = true;
  $("confirmar").textContent = "Fazendo…";
  try {
    await ask(request.path, request.body);
    notice(request.done);
  } catch (error) {
    notice(`Não deu certo: ${error.message}`, true);
  }
  $("confirmar").textContent = label;
  $("confirma").close();
  await refresh();
  ($(request.focus) || $(`f-${filter || "todas"}`))?.focus();
}
