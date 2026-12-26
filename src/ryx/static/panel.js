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
const VIEWS = ["geral", "tarefas", "mesh", "sistema", "politicas", "compatibilidade", "registro"];
const PARTS = ["sistema", "politicas", "compatibilidade"]; // três páginas dentro da aba Sistema
const FILTERS = [["", "Todas"], ["QUEUED", "Na fila"], ["RUNNING", "Rodando"], ["SUCCEEDED", "Concluídas"], ["FAILED", "Com falha"], ["CANCELLED", "Canceladas"]];
const RECENT = 5;
const MAP_PEERS = 8;
const MAP_PEERS_NARROW = 5; // na largura do celular, mais que isso encavala os nomes
const drawn = {};
let latest = null;
let filter = "";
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

function svg(tag, props, text) {
  const node = document.createElementNS($("svg").namespaceURI, tag);
  for (const [name, value] of Object.entries(props)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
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

function copyable(text) {
  const button = el("button", { type: "button", text: "Copiar", "aria-label": `Copiar ${text}`, on: async () => {
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copiado";
    } catch {
      button.textContent = "Selecione e copie";
    }
    setTimeout(() => { button.textContent = "Copiar"; }, 2000);
  } });
  return el("div", { class: "copy" }, command(text), button);
}
const empty = (text, example) =>
  el("div", { class: "empty" }, el("p", { class: "quiet", text }), example ? copyable(example) : null);

function drawSummary(health) {
  const alerts = health.checks.filter((check) => check.status !== "ok");
  if (!alerts.length) return [el("p", { class: "quiet", text: `${plural(health.checks.length, "checagem passou", "checagens passaram")}.` })];
  alerts.sort((a, b) => (b.status === "fail") - (a.status === "fail"));
  const list = alerts.slice(0, 3).map((check) => {
    const [tone, mark, label] = CHECK[check.status] || UNKNOWN;
    return el("li", {}, el("span", { class: `mark ${tone}`, role: "img", "aria-label": label, text: mark }),
      el("div", {}, el("p", { class: "why", text: `${check.name}: ${check.detail}` }), check.fix ? el("p", { class: "meta", text: check.fix }) : null));
  });
  return [el("ul", { class: "alerts" }, list),
    alerts.length > 3 ? el("a", { class: "more", href: "#sistema", text: `Ver mais ${plural(alerts.length - 3, "aviso", "avisos")}` }) : null];
}

/** Barra só quando há total medido. Com `warn` a cor muda; o número fica sempre à vista. */
function gauge(percent, warn) {
  const fill = el("i", { class: warn ? "warn" : null });
  fill.style.width = `${Math.min(100, Math.max(0, percent))}%`;
  return el("div", { class: "gauge", "aria-hidden": "true" }, fill);
}

function drawFacts(node) {
  const fact = (name, value, note, bar) => el("div", {}, el("dt", { text: name }),
    el("dd", { class: known(value) ? null : "unknown", text: known(value) ? value : "desconhecido" }),
    known(value) && note ? el("dd", { class: "meta", text: note }) : null, known(value) ? bar : null);
  const total = node.mem_total_mb;
  const free = node.mem_available_mb;
  const plugged = known(node.charging) ? (node.charging ? "na tomada" : "fora da tomada") : null;
  return [el("dl", { class: "facts" },
    fact("Memória livre", known(free) ? size(free) : null, known(total) ? `de ${size(total)}` : null,
      known(free) && total ? gauge((100 * free) / total, free / total < 0.15) : null),
    fact("Disco livre", known(node.disk_free_mb) ? size(node.disk_free_mb) : null),
    fact("Bateria", known(node.battery_percent) ? `${node.battery_percent}%` : null, plugged,
      known(node.battery_percent) ? gauge(node.battery_percent, node.battery_percent < 20) : null),
    fact("Temperatura", known(node.temperature_c) ? `${number(node.temperature_c, 1)} °C` : null),
    fact("Tarefas abertas", known(node.open_tasks) ? number(node.open_tasks) : null),
    fact("Perfil", FACT_PROFILE[node.profile]))];
}

/** Braço que sai grosso deste nó e afina até o par. Par revogado: o braço para no meio. */
function limb(x0, y0, x1, y1, bend, reach) {
  const left = [];
  const right = [];
  const [dx, dy] = [x1 - x0, y1 - y0];
  const long = Math.hypot(dx, dy) || 1;
  const [nx, ny] = [-dy / long, dx / long];
  for (let step = 0; step <= 24; step += 1) {
    const t = (step / 24) * reach;
    const sway = Math.sin(t * Math.PI * 2) * bend;
    const thick = 11 * (1 - t / reach) ** 0.8 + 1.5;
    const [x, y] = [x0 + dx * t + nx * sway, y0 + dy * t + ny * sway];
    left.push(`${(x + nx * thick).toFixed(1)} ${(y + ny * thick).toFixed(1)}`);
    right.unshift(`${(x - nx * thick).toFixed(1)} ${(y - ny * thick).toFixed(1)}`);
  }
  return `M${left.join("L")}L${right.join("L")}Z`;
}

const PEER_LOOK = { ONLINE: ["ok", "respondeu"], OFFLINE: ["bad", "não respondeu"] };
const peerLook = (peer) => (peer.state !== "AUTHORIZED" ? ["off", "revogado"] : PEER_LOOK[peer.presence] || ["unknown", "sem medida"]);

function drawMap(mesh, width) {
  if (!width) return [];
  const peers = [...mesh.peers].sort((a, b) => (a.state !== "AUTHORIZED") - (b.state !== "AUTHORIZED")).slice(0, width < 480 ? MAP_PEERS_NARROW : MAP_PEERS);
  const high = peers.length ? Math.max(272, Math.min(368, width * 0.72)) : 150;
  const [cx, cy] = [width / 2, high / 2];
  const [rx, ry] = [Math.min(width / 2 - 62, 230), high / 2 - 52];
  const most = width < 480 ? 12 : 18;
  const picture = svg("svg", { viewBox: `0 0 ${width} ${high}`, height: high, role: "img" });
  const said = peers.map((peer) => `${peer.name}, ${peerLook(peer)[1]}`).join("; ");
  picture.setAttribute("aria-label", peers.length ? `Este nó e ${plural(peers.length, "par", "pares")}: ${said}` : "Este nó, sem pares");
  const tips = [];
  peers.forEach((peer, at) => {
    const angle = ((peers.length === 1 ? -25 : -155 + (360 * at) / peers.length) * Math.PI) / 180;
    const [x, y] = [cx + rx * Math.cos(angle), cy + ry * Math.sin(angle)];
    const [tone, label] = peerLook(peer);
    picture.append(svg("path", { class: `limb ${tone}`, d: limb(cx, cy, x, y, at % 2 ? 13 : -13, tone === "off" ? 0.62 : 1) }));
    const name = [...peer.name];
    const up = y < cy; // nome para o lado de fora: o braço nunca passa por cima dele
    tips.push(svg("circle", { class: `tip ${tone}`, cx: x, cy: y, r: 11 }),
      svg("text", { x, y: up ? y - 34 : y + 28 }, name.length > most ? `${name.slice(0, most - 1).join("")}…` : peer.name),
      svg("text", { class: "note", x, y: up ? y - 18 : y + 44 }, label));
  });
  picture.append(svg("circle", { class: "self", cx, cy, r: 34 }), svg("text", { x: cx, y: cy + 5 }, "este nó"), ...tips);
  const hidden = mesh.peers.length - peers.length;
  const note = !mesh.node_id ? "Este nó ainda não tem identidade no mesh." : !peers.length ? "Nenhum par ainda." : hidden ? `E mais ${hidden} na aba Mesh.` : null;
  return [picture, note ? el("p", { class: "meta", text: note }) : null];
}

function taskRow(task, names, full) {
  const look = task.lease_expired ? ["warn", "!", "Prazo vencido"] : TASK[task.state] || UNKNOWN;
  const origin = task.origin ? ` · pedida por ${names[task.origin] || task.origin}` : "";
  const tries = task.attempts > 1 ? ` · tentativa ${task.attempts} de ${task.max_attempts}` : "";
  const steps = full && task.history.map((step) =>
    el("li", {}, when(step.at, true), el("span", {}, `${(TASK[step.to] || UNKNOWN)[2]} `, el("span", { class: "quiet", text: `(${step.why})` }))));
  return el("li", {}, el("div", { class: "row" }, status(look),
    el("div", { class: "body" },
      el("p", {}, el("span", { class: "what", text: task.kind }), " ", el("span", { class: "quiet", text: task.input })),
      task.error ? el("p", { class: "why", text: task.error }) : null,
      el("p", { class: "meta" }, when(task.updated_at), `${tries}${origin}`),
      full ? el("details", { "data-key": task.id },
        el("summary", { id: `h-${task.id}`, text: "Detalhes" }),
        el("ol", { class: "history" }, steps),
        el("p", { class: "meta" }, task.has_result ? "Ver o resultado: " : "No terminal: ", command(`ryx tasks show ${task.id}`))) : null),
    full && task.can_cancel
      ? el("button", { type: "button", id: `c-${task.id}`, "aria-label": `Cancelar a tarefa ${task.id}`, text: "Cancelar", on: () => simulate(task) })
      : null));
}

const noTasks = () => empty("Nenhuma tarefa ainda. Para ver como criar uma:", "ryx tasks submit --help");

const drawRecent = (tasks, names) => (tasks.total
  ? [el("ul", { class: "rows" }, tasks.items.slice(0, RECENT).map((task) => taskRow(task, names.names, false)))]
  : [noTasks()]);

function drawTasks(tasks, names, picked) {
  if (!tasks.total) return [noTasks()];
  const chips = FILTERS.filter(([state]) => !state || tasks.counts[state] || state === picked.state).map(([state, label]) =>
    el("button", { type: "button", id: `f-${state || "todas"}`, "aria-pressed": String(state === picked.state), on: () => { filter = state; paint(); } },
      `${label} `, el("b", { text: number(state ? tasks.counts[state] || 0 : tasks.total) })));
  const items = tasks.items.filter((task) => !picked.state || task.state === picked.state);
  return [el("div", { class: "filters", role: "group", "aria-label": "Filtrar por estado" }, chips),
    tasks.total > tasks.items.length ? el("p", { class: "quiet small", text: `A lista traz as ${tasks.items.length} mais novas de ${number(tasks.total)}.` }) : null,
    items.length ? el("ul", { class: "rows" }, items.map((task) => taskRow(task, names.names, true))) : empty("Nenhuma tarefa neste estado na lista.")];
}

function drawOutbox(outbox, names) {
  if (!outbox.total) return [empty("Nenhum pedido enviado a outro nó.")];
  const rows = outbox.items.map((item) => el("li", {}, el("div", { class: "row" }, status(TASK[item.state] || UNKNOWN),
    el("div", { class: "body" },
      el("p", {}, el("span", { class: "what", text: item.kind }), " ", el("span", { class: "quiet", text: `${item.input} para ${names.names[item.peer] || item.peer}` })),
      item.error ? el("p", { class: "why", text: item.error }) : null,
      el("p", { class: "meta" }, "criado ", when(item.created_at), ` · envio ${item.attempts} de ${item.max_attempts}`,
        item.state === "PENDING" ? [" · vence ", when(item.expires_at)] : null)))));
  return [outbox.counts.PENDING ? empty("O reenvio não é automático. Para tentar de novo:", "ryx node sync --apply") : null,
    outbox.total > outbox.items.length ? el("p", { class: "quiet small", text: `Mostrando os ${outbox.items.length} mais novos de ${number(outbox.total)}.` }) : null,
    el("ul", { class: "rows" }, rows)];
}

/** Liberação que deixou de valer: o par fica sem rodar até a pessoa decidir. */
function drawWaiting(items) {
  if (!items.length) return null;
  const rows = items.map((item) => {
    const queued = !known(item.queued) ? "Tarefas dele na fila: desconhecido."
      : item.queued ? `Na fila: ${plural(item.queued, "tarefa dele", "tarefas dele")}. Se a fila rodar antes da nova liberação, o ryx cancela.` : null;
    return el("li", {}, status(["warn", "!", "Liberação sem valor"]),
      el("p", { class: "why", text: `${item.name} não pode mais rodar ${item.kind} aqui: a liberação gravada não corresponde mais a este par.` }),
      queued ? el("p", { class: "meta", text: queued }) : null,
      item.can_renew ? el("p", { class: "meta" }, "Para liberar de novo: ", command(`ryx node grant ${item.peer} ${item.kind} --apply --yes`))
        : el("p", { class: "meta", text: "Este tipo de tarefa não pode ser liberado nesta versão do ryx." }));
  });
  return el("div", {}, el("h2", { text: "Esperando sua decisão" }), el("ul", { class: "rows waiting" }, rows));
}

function drawMesh(mesh) {
  if (!mesh.node_id) return [empty("Este nó ainda não tem identidade. Para criar:", "ryx node init --apply")];
  const own = el("div", { class: "own" }, el("p", { class: "meta", text: "Identidade deste nó" }), el("p", {}, el("code", { text: mesh.node_id })),
    el("p", { class: "meta" }, el("code", { text: mesh.fingerprint })));
  if (!mesh.peers.length) return [own, empty("Nenhum par. Para ver como parear:", "ryx node pair --help")];
  const line = (name, value) => [el("dt", { text: name }), el("dd", {}, value)];
  const cards = mesh.peers.map((peer) => {
    const revoked = peer.state !== "AUTHORIZED";
    return el("li", {}, el("p", { class: "what", text: peer.name }),
      revoked ? status(["off", "–", "Revogado, sem acesso"]) : status(PRESENCE[peer.presence] || ["unknown", "?", "presença desconhecida"]),
      el("dl", {},
        revoked ? null : line("Pode rodar", peer.grants.length ? peer.grants.join(", ") : "nada"),
        revoked ? null : line("Endereço", peer.address || "sem endereço"),
        revoked ? null : line("Respondeu", known(peer.seen_seconds_ago) ? `há ${span(peer.seen_seconds_ago)}` : "nunca"),
        line("Id", el("code", { text: peer.id }))));
  });
  const stale = mesh.peers.some((peer) => peer.state === "AUTHORIZED" && peer.address && !peer.presence);
  return [drawWaiting(mesh.waiting), own, stale ? empty("O painel não chama os pares. Para medir a presença:", "ryx node check") : null, el("ul", { class: "peers" }, cards)];
}

const lines = (items) => el("ul", { class: "rows lines" }, items);

const drawAi = (ai) => [lines(ai.adapters.map((item) => el("li", {},
  el("span", {}, el("span", { class: "what", text: item.name }), item.chosen ? el("span", { class: "quiet", text: " (em uso)" }) : null),
  el("p", { class: "meta", text: item.detail + (item.external ? ". Manda o pedido para fora do aparelho" : "") }),
  status(ADAPTER[item.state] || UNKNOWN))))];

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
const LOG_TONE = { WARNING: "warn", ERROR: "bad", CRITICAL: "bad" };

function drawLog(log) {
  if (!log.exists) return [empty("Sem registro em arquivo. Para gravar, rode os comandos com:", "RYX_LOG_FILE=1")];
  if (!log.lines.length) return [empty("O arquivo de registro está vazio.")];
  const rows = [...log.lines].reverse().map((line) => {
    const [, at, level, message] = LOG_LINE.exec(line) || [];
    return at
      ? el("li", {}, el("span", { class: "quiet", text: at }), el("span", { class: LOG_TONE[level] || "quiet", text: level }), el("span", { text: message }))
      : el("li", {}, el("span", { class: "full", text: line }));
  });
  return [el("p", { class: "quiet small", text: `Últimas ${plural(rows.length, "linha", "linhas")}, a mais nova primeiro.` }), el("ul", { class: "log" }, rows)];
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

function badge(id, count, tone, label) {
  $(id).className = `badge ${tone}`;
  $(id).replaceChildren(...(count ? [document.createTextNode(count > 99 ? "99+" : count)] : []));
  if (count) $(id).setAttribute("aria-label", `, ${label}`);
}

function paintMap() {
  if (!latest) return;
  const width = Math.round(document.querySelector('[data-body="mapa"]').clientWidth);
  if (width) draw("mapa", [latest.mesh, width], drawMap);
}

function paint() {
  const { health, node, tasks, mesh } = latest;
  const named = { names: Object.fromEntries((mesh.peers || []).map((peer) => [peer.id, peer.name])) };
  $("t-resumo").textContent = (health.status === "ok" && NODE[health.node_state]) || "Estado deste nó desconhecido";
  draw("resumo", [health], drawSummary);
  paintMap();
  draw("medidas", [node], drawFacts);
  draw("recentes", [tasks, named], drawRecent);
  draw("tarefas", [tasks, named, { state: filter }], drawTasks);
  draw("saida", [latest.outbox, named], drawOutbox);
  draw("pares", [mesh], drawMesh);
  draw("ia", [latest.ai], drawAi);
  draw("checagens", [health], drawChecks);
  draw("capacidades", [health], drawCapabilities);
  draw("limites", [latest.policy], drawPolicy);
  draw("rotinas", [latest.routines], drawRoutines);
  draw("modulos", [latest.modules], drawModules);
  draw("plataforma", [latest.platform], drawPlatform);
  draw("efeitos", [latest.gates], drawGates);
  draw("registro", [latest.log], drawLog);
  const open = (tasks.counts && (tasks.counts.QUEUED || 0) + (tasks.counts.RUNNING || 0)) || 0;
  badge("n-tarefas", open, "", plural(open, "aberta", "abertas"));
  const waiting = (mesh.waiting || []).length;
  badge("n-mesh", waiting, "warn", plural(waiting, "decisão esperando você", "decisões esperando você"));
  const wrong = (health.checks || []).filter((check) => check.status !== "ok");
  badge("n-sistema", wrong.length, wrong.some((check) => check.status === "fail") ? "bad" : "warn", plural(wrong.length, "aviso", "avisos"));
}

function show(state) {
  csrf = state.csrf;
  latest = state;
  paint();
  for (const item of document.querySelectorAll("time[data-relative]")) item.textContent = relative(new Date(item.dateTime));
  $("versao").textContent = `ryx ${state.version}`;
  lastSeen = new Date();
  $("medido").textContent = `Lido às ${lastSeen.toLocaleTimeString("pt-BR")}`;
}

/** A aba fica no endereço: recarregar e o botão de voltar funcionam. */
function route() {
  const name = location.hash.slice(1) || "geral";
  if (!VIEWS.includes(name)) return;
  for (const view of VIEWS) $(`v-${view}`).hidden = view !== name;
  const part = PARTS.includes(name);
  $("partes").hidden = !part;
  for (const link of document.querySelectorAll(".tabs a, .parts a")) {
    if (link.hash === `#${name}` || (part && link.hash === "#sistema" && link.closest(".tabs"))) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  window.scrollTo(0, 0);
  paintMap();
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
  ($(`h-${request.id}`) || $(`f-${filter || "todas"}`))?.focus();
}

$("atualizar").addEventListener("click", () => refresh(true));
$("voltar").addEventListener("click", () => $("confirma").close());
$("confirmar").addEventListener("click", confirmCancel);
$("confirma").addEventListener("close", () => { pending = null; });
window.addEventListener("hashchange", route);
new ResizeObserver(paintMap).observe(document.querySelector('[data-body="mapa"]'));
const idle = () => { if (!document.hidden && !$("confirma").open) refresh(); };
document.addEventListener("visibilitychange", idle);
setInterval(idle, REFRESH_MS);
route();
refresh();
