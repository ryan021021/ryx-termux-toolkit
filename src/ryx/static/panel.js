"use strict";
// Todo texto entra por textContent: nome de par, erro de tarefa e linha de log são dados, nunca HTML.
// Valor null quer dizer "não medido" e vira "desconhecido"; nunca zero, nunca vazio.

const REFRESH_MS = 30000;
const UNKNOWN = ["unknown", "?", "desconhecido"];
const TASK = {
  CREATED: ["info", "·", "Criada"],
  VALIDATED: ["info", "·", "Validada"],
  QUEUED: ["info", "○", "Na fila"],
  RUNNING: ["info", "▸", "Rodando"],
  SUCCEEDED: ["ok", "✓", "Concluída"],
  FAILED: ["bad", "×", "Falhou"],
  CANCELLED: ["off", "–", "Cancelada"],
  PENDING: ["info", "○", "Pendente"],
  EXPIRED: ["warn", "!", "Venceu"],
};
const CHECK = { ok: ["ok", "✓", "Certo"], warn: ["warn", "!", "Aviso"], fail: ["bad", "×", "Falha"] };
const NODE = {
  HEALTHY: "Este nó está saudável",
  DEGRADED: "Este nó funciona, com avisos",
  BLOCKED: "Este nó tem falha para corrigir",
  OFFLINE: "Este nó está fora do ar",
};
const CAPABILITY = {
  SUPPORTED: ["ok", "✓", "Disponível"],
  UNSUPPORTED: ["off", "–", "Não disponível"],
  TEMPORARILY_UNAVAILABLE: ["warn", "!", "Sem resposta"],
  NEEDS_CONFIGURATION: ["warn", "!", "Falta configurar"],
};
const CAPABILITY_NAME = {
  "runtime.python": "Python",
  "command.git": "git",
  "command.ssh": "ssh",
  "command.curl": "curl",
  "proc.loadavg": "Carga do sistema",
  "proc.meminfo": "Memória do sistema",
  "battery.read": "Leitura da bateria",
};
const PRESENCE = { ONLINE: ["ok", "✓", "Respondeu"], OFFLINE: ["bad", "×", "Não respondeu"] };
const ADAPTER = {
  HEALTHY: ["ok", "✓", "Pronto"],
  DISABLED: ["off", "–", "Desligado"],
  CONFIGURATION_REQUIRED: ["warn", "!", "Falta configurar"],
};
const FACT_PROFILE = { personal: "Pessoal", worker: "Trabalho (worker)", dedicated: "Dedicado" };

const $ = (id) => document.getElementById(id);
const drawn = {};
let csrf = "";
let loading = false;
let lastSeen = null;
let pending = null;

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "on") node.addEventListener("click", value);
    else if (name === "text") node.textContent = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return node;
}

const status = ([tone, mark, label]) =>
  el("span", { class: `st ${tone}` }, el("span", { class: "mark", "aria-hidden": "true", text: mark }), label);
const known = (value) => value !== null && value !== undefined;
const number = (value, digits = 0) => value.toLocaleString("pt-BR", { maximumFractionDigits: digits });
const size = (mb) => (mb >= 1024 ? `${number(mb / 1024, 1)}\u00a0GB` : `${number(mb)}\u00a0MB`);
const plural = (count, one, many) => `${number(count)} ${count === 1 ? one : many}`;

function span(seconds) {
  if (seconds < 60) return "menos de 1 min";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h`;
  return plural(Math.floor(seconds / 86400), "dia", "dias");
}

function relative(date) {
  const seconds = (Date.now() - date.getTime()) / 1000;
  return seconds < 0 ? `daqui a ${span(-seconds)}` : `há ${span(seconds)}`;
}

/** Aceita ISO ou segundos desde 1970. Data que não dá para ler aparece como desconhecida. */
function when(value, absolute) {
  const date = new Date(typeof value === "number" ? value * 1000 : (value ?? NaN));
  if (Number.isNaN(date.getTime())) return el("span", { class: "unknown", text: "data desconhecida" });
  const full = date.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "medium" });
  const props = { datetime: date.toISOString(), title: full, text: absolute ? full : relative(date) };
  if (!absolute) props["data-relative"] = true;
  return el("time", props);
}

function draw(name, data, build) {
  const text = JSON.stringify(data);
  if (drawn[name] === text) return; // sem mudança, não mexe: preserva foco, seleção e rolagem
  drawn[name] = text;
  const body = document.querySelector(`[data-body="${name}"]`);
  const open = new Set([...body.querySelectorAll("details[open]")].map((item) => item.dataset.key));
  const focused = body.contains(document.activeElement) ? document.activeElement.id : "";
  let parts;
  if (data.some((item) => item.status === "error")) {
    const failed = data.find((item) => item.status === "error");
    parts = [el("p", {}, status(["bad", "×", "Não deu para ler"])), el("p", { class: "why", text: failed.detail })];
  } else if (data.some((item) => item.status === "off")) {
    const closed = data.find((item) => item.status === "off");
    parts = [el("p", { class: "quiet", text: closed.detail })];
  } else {
    parts = build(...data);
  }
  body.replaceChildren(...parts.flat().filter(Boolean));
  for (const item of body.querySelectorAll("details")) item.open = open.has(item.dataset.key);
  if (focused) $(focused)?.focus();
}

/** Comando para copiar: quebra a linha entre as palavras, nunca no meio de "--apply". */
const command = (text) =>
  el("code", {}, text.split(" ").map((word, at) => [at ? " " : "", el("span", { class: "word", text: word })]).flat());
const empty = (text, example) => el("p", { class: "quiet" }, text, " ", example ? command(example) : null);

function counts(data) {
  const order = Object.keys(TASK).filter((state) => data.counts[state]);
  const parts = order.map((state) =>
    el("li", {}, status([TASK[state][0], TASK[state][1], `${TASK[state][2]}: ${number(data.counts[state])}`])));
  const rest = data.total > data.items.length
    ? el("p", { class: "quiet small", text: `Mostrando as ${data.items.length} mais novas de ${number(data.total)}.` })
    : null;
  return [el("p", {}, el("span", { class: "quiet", text: `${number(data.total)} no total` })), el("ul", { class: "counts" }, parts), rest];
}

function drawSummary(health, node) {
  const facts = [];
  const add = (name, value) =>
    facts.push(el("div", {}, el("dt", { text: name }), el("dd", { class: known(value) ? null : "unknown", text: known(value) ? value : "desconhecido" })));
  const parts = [];
  const alerts = health.checks.filter((check) => check.status !== "ok");
  if (alerts.length) {
    parts.push(el("ul", { class: "alerts" }, alerts.map((check) =>
      el("li", {}, status(CHECK[check.status] || UNKNOWN), el("div", {},
        el("p", { class: "why", text: `${check.name}: ${check.detail}` }),
        check.fix ? el("p", { class: "meta", text: check.fix }) : null)))));
  }
  if (node.status === "ok") {
    const total = known(node.mem_total_mb) ? ` de ${size(node.mem_total_mb)}` : "";
    const plugged = known(node.charging) ? (node.charging ? ", na tomada" : ", fora da tomada") : "";
    add("Perfil", FACT_PROFILE[node.profile]);
    add("Memória livre", known(node.mem_available_mb) ? size(node.mem_available_mb) + total : null);
    add("Disco livre", known(node.disk_free_mb) ? size(node.disk_free_mb) : null);
    add("Bateria", known(node.battery_percent) ? `${node.battery_percent}%${plugged}` : null);
    add("Temperatura", known(node.temperature_c) ? `${number(node.temperature_c, 1)} °C` : null);
    add("Tarefas abertas", known(node.open_tasks) ? number(node.open_tasks) : null);
    parts.push(el("dl", { class: "facts" }, facts));
  } else {
    parts.push(el("p", { class: "quiet", text: node.detail }));
  }
  return parts;
}

function taskRow(task, names) {
  const look = task.lease_expired ? ["warn", "!", "Interrompida, prazo vencido"] : TASK[task.state] || UNKNOWN;
  const origin = task.origin ? `, pedida por ${names[task.origin] || task.origin}` : "";
  const steps = task.history.map((step) =>
    el("li", {}, when(step.at, true), el("span", {}, `${(TASK[step.to] || UNKNOWN)[2]} `, el("span", { class: "quiet", text: `(${step.why})` }))));
  return el("li", {}, el("div", { class: "row" },
    el("div", {},
      el("div", { class: "head" }, status(look), el("span", { class: "what", text: `${task.kind} ${task.input}` })),
      task.error ? el("p", { class: "why", text: task.error }) : null,
      el("p", { class: "meta" }, el("code", { text: task.id }), " · ", when(task.updated_at),
        ` · tentativa ${task.attempts} de ${task.max_attempts}${origin}`),
      el("details", { "data-key": task.id },
        el("summary", { id: `h-${task.id}`, text: "Histórico" }),
        el("ol", { class: "history" }, steps),
        task.has_result ? el("p", { class: "meta" }, "Resultado: ", command(`ryx tasks show ${task.id}`)) : null)),
    task.can_cancel
      ? el("button", { type: "button", id: `c-${task.id}`, "aria-label": `Cancelar a tarefa ${task.id}`, text: "Cancelar…", on: () => simulate(task) })
      : null));
}

function drawTasks(tasks, names) {
  if (!tasks.total) return [empty("Nenhuma tarefa ainda. Para ver como criar uma:", "ryx tasks submit --help")];
  return [counts(tasks), el("ul", { class: "rows" }, tasks.items.map((task) => taskRow(task, names.names)))];
}

function drawOutbox(outbox, names) {
  if (!outbox.total) return [empty("Nenhum pedido enviado a outro nó.")];
  const rows = outbox.items.map((item) => el("li", {},
    el("div", { class: "head" }, status(TASK[item.state] || UNKNOWN),
      el("span", { class: "what", text: `${item.kind} ${item.input}` }),
      el("span", { class: "quiet", text: `para ${names.names[item.peer] || item.peer}` })),
    item.error ? el("p", { class: "why", text: item.error }) : null,
    el("p", { class: "meta" }, "criado ", when(item.created_at), ` · envio ${item.attempts} de ${item.max_attempts}`,
      item.state === "PENDING" ? [" · prazo ", when(item.expires_at)] : null)));
  const waiting = outbox.counts.PENDING
    ? empty("O reenvio não é automático. Para tentar de novo:", "ryx node sync --apply") : null;
  return [counts(outbox), waiting, el("ul", { class: "rows" }, rows)];
}

function drawMesh(mesh) {
  if (!mesh.node_id) return [empty("Este nó ainda não tem identidade. Para criar:", "ryx node init --apply")];
  const own = el("p", { class: "meta" }, "Este nó: ", el("code", { text: mesh.node_id }), " ", el("code", { text: mesh.fingerprint }));
  if (!mesh.peers.length) return [own, empty("Nenhum par.", "ryx node pair --help")];
  const rows = mesh.peers.map((peer) => {
    const revoked = peer.state !== "AUTHORIZED";
    const seen = known(peer.seen_seconds_ago) ? `última resposta há ${span(peer.seen_seconds_ago)}` : "nunca respondeu a este nó";
    const grants = peer.grants.length ? `Pode rodar aqui: ${peer.grants.join(", ")}` : "Não pode rodar nada aqui";
    return el("li", {},
      el("span", { class: "what", text: peer.name }),
      revoked ? status(["off", "–", "Revogado"]) : status(PRESENCE[peer.presence] || ["unknown", "?", "presença desconhecida"]),
      el("p", { class: "meta", text: revoked ? "Sem acesso a este nó" : grants }),
      revoked ? null : el("p", { class: "meta", text: `${peer.address || "sem endereço"} · ${seen}` }),
      el("p", { class: "meta" }, el("code", { text: peer.id })));
  });
  const stale = mesh.peers.some((peer) => peer.state === "AUTHORIZED" && peer.address && !peer.presence);
  return [own, el("ul", { class: "rows pairs" }, rows),
    stale ? empty("O painel não chama os pares. Para medir a presença:", "ryx node check") : null];
}

const drawAi = (ai) => [el("ul", { class: "rows pairs" }, ai.adapters.map((item) => el("li", {},
  el("span", {}, el("span", { class: "what", text: item.name }), item.chosen ? el("span", { class: "quiet", text: " (em uso)" }) : null),
  status(ADAPTER[item.state] || UNKNOWN),
  el("p", { class: "meta", text: item.detail + (item.external ? ". Manda o pedido para fora do aparelho" : "") }))))];

const drawChecks = (health) => [el("p", { class: "quiet small" }, "Medidas ", when(health.measured_at)), el("ul", { class: "rows pairs" }, health.checks.map((check) => el("li", {},
  el("span", { class: "what", text: check.name }), status(CHECK[check.status] || UNKNOWN),
  el("p", { class: "meta", text: check.detail }))))];

const drawCapabilities = (health) => [el("ul", { class: "rows pairs" }, health.capabilities.map((item) => el("li", {},
  el("span", { class: "what", text: CAPABILITY_NAME[item.id] || item.id }),
  status(item.stale ? UNKNOWN : CAPABILITY[item.state] || UNKNOWN),
  el("p", { class: "meta", text: item.evidence }))))];

function drawLog(log) {
  if (!log.exists) return [empty("Sem registro em arquivo. Para gravar, rode os comandos com", "RYX_LOG_FILE=1")];
  if (!log.lines.length) return [empty("O arquivo de registro está vazio.")];
  return [el("pre", { class: "log", tabindex: "0", role: "region", "aria-label": "Últimas linhas do registro", text: log.lines.join("\n") })];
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
    options.headers = { "Content-Type": "application/json", "X-Ryx-CSRF": csrf };
    options.body = JSON.stringify(body);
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

function show(state) {
  const health = state.health;
  csrf = state.csrf;
  const named = { names: Object.fromEntries((state.mesh.peers || []).map((peer) => [peer.id, peer.name])) };
  const measured = health.status === "ok";
  $("t-resumo").textContent = (measured && NODE[health.node_state]) || "Estado deste nó desconhecido";
  draw("resumo", [health, state.node.status === "ok" ? state.node : { ...state.node, status: "" }], drawSummary);
  draw("tarefas", [state.tasks, named], drawTasks);
  draw("saida", [state.outbox, named], drawOutbox);
  draw("pares", [state.mesh], drawMesh);
  draw("ia", [state.ai], drawAi);
  draw("checagens", [health], drawChecks);
  draw("capacidades", [health], drawCapabilities);
  draw("registro", [state.log], drawLog);
  for (const item of document.querySelectorAll("time[data-relative]")) item.textContent = relative(new Date(item.dateTime));
  lastSeen = new Date();
  $("medido").textContent = `Lido às ${lastSeen.toLocaleTimeString("pt-BR")}`;
}

async function refresh(byHand) {
  if (loading) return;
  loading = true;
  $("atualizar").disabled = !lastSeen;
  $("conteudo").setAttribute("aria-busy", "true");
  try {
    show(await ask("/api/state"));
    if (byHand || $("aviso").dataset.offline) notice("");
  } catch (error) {
    if (!(error instanceof PanelError)) throw error;
    if (lastSeen) {
      notice(`${error.message} O que está na tela é das ${lastSeen.toLocaleTimeString("pt-BR")} e pode ter mudado.`, true, true);
    } else {
      notice(error.message, true, true);
      $("t-resumo").textContent = "Estado deste nó desconhecido";
      $("medido").textContent = "Nada lido ainda";
      for (const body of document.querySelectorAll("[data-body]")) body.replaceChildren(el("p", { class: "quiet", text: "Sem dados." }));
    }
  } finally {
    loading = false;
    $("atualizar").disabled = false;
    $("conteudo").setAttribute("aria-busy", "false");
  }
}

async function simulate(task) {
  pending = null;
  $("confirmar").disabled = true;
  $("simulacao").replaceChildren(el("p", { class: "quiet", text: "Simulando…" }));
  $("confirma").showModal();
  $("voltar").focus();
  try {
    const plan = await ask("/api/tasks/cancel", { id: task.id });
    pending = { id: task.id, plan: plan.plan };
    $("simulacao").replaceChildren(
      el("p", {}, el("strong", { text: `${task.kind} ${task.input}` })),
      el("p", { text: "Ela sai da fila e não roda mais. O registro continua na lista. Não dá para desfazer; para rodar, crie outra." }),
      el("p", { class: "meta" }, "O mesmo que ", command(`ryx tasks cancel ${task.id} --apply`)));
    $("confirmar").disabled = false;
  } catch (error) {
    $("simulacao").replaceChildren(el("p", { class: "why", text: `Não dá para cancelar: ${error.message}` }));
  }
}

async function confirmCancel() {
  if (!pending) return;
  const request = pending;
  pending = null;
  $("confirmar").disabled = true;
  try {
    await ask("/api/tasks/cancel", request);
    notice(`Tarefa ${request.id} cancelada.`);
  } catch (error) {
    notice(`A tarefa ${request.id} não foi cancelada: ${error.message}`, true);
  }
  $("confirma").close();
  await refresh();
  $(`h-${request.id}`)?.focus();
}

$("atualizar").addEventListener("click", () => refresh(true));
$("voltar").addEventListener("click", () => $("confirma").close());
$("confirmar").addEventListener("click", confirmCancel);
$("confirma").addEventListener("close", () => { pending = null; });
const idle = () => { if (!document.hidden && !$("confirma").open) refresh(); };
document.addEventListener("visibilitychange", idle);
setInterval(idle, REFRESH_MS);
refresh();
