"use strict";
// Todo texto entra por textContent: nome de par, erro de tarefa e linha de log são dados, nunca HTML.
// Valor null quer dizer "não medido" e vira "desconhecido"; nunca zero, nunca vazio.
// O bicho da abertura é um mostrador: cada braço segura um serviço (ou um par, na aba Mesh).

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
const SERVICE = {
  RUNNING: ["ok", "✓", "No ar"],
  STOPPED: ["off", "–", "Parado"],
  FAILING: ["bad", "×", "Caindo"],
};
const ORDER = {
  start: { title: "Ligar", button: "Ligar", done: "ligado" },
  stop: { title: "Parar", button: "Parar", done: "parado", danger: true },
  restart: { title: "Religar", button: "Religar", done: "religado", danger: true },
  enable: { title: "Ligar sozinho:", button: "Ativar", done: "agora liga sozinho" },
  disable: { title: "Não ligar mais sozinho:", button: "Desativar", done: "não liga mais sozinho" },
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
const BRAIN = {
  rules: ["Regras fixas", "Responde aqui mesmo, sem modelo e sem rede. Só entende pedidos do tipo TAREFA ARQUIVO.", 'ryx ai propose "checksum config.toml"'],
  llama: ["Modelo neste aparelho", "Fala com o llama-server que você ligar. Nada sai daqui.", 'ryx ai ask "sua pergunta" --adapter llama'],
  colab: ["Seu Google Colab", "Usa o modelo que você ligou no notebook. O pedido sai do aparelho pelo seu túnel.", "ryx ai chat --adapter colab --share"],
  claude: ["Claude Code", "Usa a sua conta. O pedido sai do aparelho e gasta crédito, até o teto por pergunta.", 'ryx ai ask "sua pergunta" --adapter claude --share'],
};
const FACT_PROFILE = { personal: "Pessoal", worker: "Trabalho (worker)", dedicated: "Dedicado" };

const $ = (id) => document.getElementById(id);
const VIEWS = ["servidor", "tarefas", "mesh", "ia", "sistema", "politicas", "compatibilidade", "registro"];
const PAGES = [["servidor", "Servidor"], ["tarefas", "Tarefas"], ["mesh", "Mesh"], ["ia", "IA"], ["sistema", "Checagens"], ["politicas", "Políticas"], ["compatibilidade", "Compatibilidade"], ["registro", "Registro"]];
const PARTS = ["sistema", "politicas", "compatibilidade"]; // três páginas dentro da aba Sistema
const FILTERS = [["", "Todas"], ["QUEUED", "Na fila"], ["RUNNING", "Rodando"], ["SUCCEEDED", "Concluídas"], ["FAILED", "Com falha"], ["CANCELLED", "Canceladas"]];
const RECENT = 5;
const ARMS = 8;
const HISTORY = 240; // medidas guardadas só nesta aba: duas horas, de 30 em 30 s
const FOUND = 40;
const drawn = {};
const samples = [];
let latest = null;
let filter = "";
let needle = "";
let csrf = "";
let loading = false;
let lastSeen = null;
let pending = null;
let commands = null;
let source = ""; // de quem é o registro na tela; vazio é o próprio ryx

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

function svg(tag, props, text, children) {
  const node = document.createElementNS($("svg").namespaceURI, tag);
  for (const [name, value] of Object.entries(props)) if (value !== "") node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  if (children) node.append(...children.filter(Boolean));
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
  if (!alerts.length) return [el("p", { class: "quiet", text: `Nada. ${plural(health.checks.length, "checagem passou", "checagens passaram")}.` })];
  alerts.sort((a, b) => (b.status === "fail") - (a.status === "fail"));
  const list = alerts.slice(0, 4).map((check) => {
    const [tone, mark, label] = CHECK[check.status] || UNKNOWN;
    return el("li", {}, el("span", { class: `mark ${tone}`, role: "img", "aria-label": label, text: mark }),
      el("div", {}, el("p", { class: "why", text: `${check.name}: ${check.detail}` }), check.fix ? el("p", { class: "meta", text: check.fix }) : null));
  });
  return [el("ul", { class: "alerts" }, list)];
}

const running = (server) => server.services.filter((item) => item.state === "RUNNING");
const sshUp = (server) => running(server).some((item) => item.name === "sshd");

function serverTitle(server) {
  if (server.status !== "ok") return "Estado do servidor desconhecido";
  if (!server.supported) return "Este sistema não é um servidor ryx";
  if (!server.installed) return "Falta preparar o servidor";
  if (server.services.some((item) => item.state === "FAILING")) return "Tem serviço caindo";
  if (server.supervisor === false) return "Supervisor desligado";
  return running(server).length ? "Servidor no ar" : "Servidor parado";
}

/** O olho do bicho diz o mesmo que o título, com outra cor e outra abertura. */
function serverMood(server) {
  if (server.status !== "ok" || !server.supported || !server.installed) return "off";
  if (server.services.some((item) => item.state === "FAILING")) return "bad";
  return server.supervisor === false ? "warn" : running(server).length ? "ok" : "off";
}

function drawServer(server) {
  const up = known(server.uptime_s) ? `Aparelho ligado há ${span(server.uptime_s)}. ` : "";
  if (!server.supported) return [el("p", { class: "say", text: `${up}Os serviços funcionam no Termux, em qualquer celular Android. Aqui ficam as medidas, as tarefas e o mesh.` })];
  if (!server.installed) return [el("p", { class: "say", text: "Instale o supervisor, que religa o que cair, e depois prepare o acesso por SSH:" }),
    copyable("pkg install termux-services openssh"), copyable("ryx server setup")];
  const total = server.services.length;
  const count = total ? `${number(running(server).length)} de ${plural(total, "serviço", "serviços")} no ar. ` : "Nenhum serviço cadastrado. ";
  const boot = server.boot ? "Liga junto com o celular." : "Não liga junto com o celular.";
  const enter = !sshUp(server) ? [el("p", { class: "quiet", text: "Ninguém entra por SSH: o sshd não está no ar pelo supervisor." }), copyable("ryx server setup")]
    : server.address && server.user ? [el("p", { class: "quiet", text: "Para entrar, na mesma rede:" }), copyable(`ssh -p ${server.ssh_port} ${server.user}@${server.address}`)]
      : [el("p", { class: "quiet", text: "Endereço na rede desconhecido." })];
  return [el("p", { class: "say", text: `${count}${up}${boot}` }), ...enter];
}

// ---- o bicho ------------------------------------------------------------------------------------

// Ponta de cada braço (fração da cena), direção em que ele sai da cabeça e se passa por trás.
const REACH = [
  [0.13, 0.2, 172, 1], [0.1, 0.52, 150, 0], [0.2, 0.8, 128, 1], [0.39, 0.87, 104, 0],
  [0.62, 0.88, 78, 1], [0.81, 0.78, 50, 0], [0.9, 0.5, 28, 1], [0.86, 0.18, 8, 0],
];
const PLACE = [7, 0, 6, 1, 5, 2, 4, 3]; // os primeiros da lista ficam nos braços mais altos
const HALF = "M0-200C38-178 66-140 74-94C80-60 70-32 60-10C54 6 56 22 70 44L0 52Z";
const FIN = "M44-168C92-186 134-146 128-92C112-108 92-106 72-84C74-116 64-144 44-168Z";
const BROW = "M6-6C22-34 50-40 74-26L64-10C46-20 28-16 14 6Z";
const EYE = "M16 8C28-8 46-14 62-6C56 12 36 20 16 8Z";
const PLATES = ["M0-150L22-132L0-112", "M0-116L28-94L0-70", "M0-76L24-58L0-36"];

/** Centro do braço: sai da cabeça numa curva e termina enrolado em volta da ponta. */
function spine(x0, y0, tipX, tipY, aim, turn, wide, tight, rounds) {
  const [dx, dy] = [tipX - x0, tipY - y0];
  const long = Math.hypot(dx, dy) || 1;
  const [ux, uy] = [dx / long, dy / long];
  const start = turn > 0 ? Math.atan2(-ux, uy) : Math.atan2(ux, -uy);
  const [ex, ey] = [tipX + wide * Math.cos(start), tipY + wide * Math.sin(start)];
  const way = (aim * Math.PI) / 180;
  const [ax, ay] = [x0 + Math.cos(way) * long * 0.52, y0 + Math.sin(way) * long * 0.52];
  const [bx, by] = [ex - ux * long * 0.3, ey - uy * long * 0.3];
  const points = [];
  for (let step = 0; step < 44; step += 1) {
    const t = step / 44;
    const r = 1 - t;
    points.push([r ** 3 * x0 + 3 * r * r * t * ax + 3 * r * t * t * bx + t ** 3 * ex, r ** 3 * y0 + 3 * r * r * t * ay + 3 * r * t * t * by + t ** 3 * ey]);
  }
  for (let step = 0; step <= 30; step += 1) {
    const t = step / 30;
    const angle = start + turn * t * rounds * Math.PI * 2;
    const far = wide + (tight - wide) * t;
    points.push([tipX + far * Math.cos(angle), tipY + far * Math.sin(angle)]);
  }
  return points;
}

/** Contorno, sombra, fio de luz e ventosas de um braço. */
function limb(points, thick, turn, tone, back) {
  const last = points.length - 1;
  const [outer, middle, inner, cups] = [[], [], [], []];
  let walked = 0;
  points.forEach(([x, y], at) => {
    const [px, py] = points[Math.max(0, at - 1)];
    const [qx, qy] = points[Math.min(last, at + 1)];
    const size = Math.hypot(qx - px, qy - py) || 1;
    const [nx, ny] = [(-(qy - py) / size) * turn, ((qx - px) / size) * turn];
    const half = thick * (1 - at / last) ** 0.72 + 1.2;
    const put = (list, much) => list.push(`${(x + nx * much).toFixed(1)} ${(y + ny * much).toFixed(1)}`);
    put(outer, -half);
    put(middle, half * 0.15);
    put(inner, half);
    walked += Math.hypot(x - px, y - py);
    if (at > 9 && at < last - 3 && walked > half * 1.35) {
      walked = 0;
      cups.push(svg("circle", { class: "cup", cx: (x + nx * half * 0.62).toFixed(1), cy: (y + ny * half * 0.62).toFixed(1), r: Math.max(0.9, half * 0.3).toFixed(1) }));
    }
  });
  const ring = (one, two) => `M${one.join("L")}L${[...two].reverse().join("L")}Z`;
  return svg("g", { class: `limb ${tone}${back ? " back" : ""}` }, undefined, [
    svg("path", { class: "flesh", d: ring(outer, inner) }), svg("path", { class: "shade", d: ring(middle, inner) }),
    svg("path", { class: "rim", d: `M${outer.slice(4).join("L")}` }), ...cups]);
}

function head(x, y, size, mood) {
  const both = (make) => [make(""), make("scale(-1 1)")];
  return svg("g", { class: `head ${mood}`, transform: `translate(${x} ${y}) scale(${size})` }, undefined, [
    ...both((flip) => svg("path", { class: flip ? "fin dark" : "fin", d: FIN, transform: flip })),
    svg("path", { class: "flesh", d: HALF }), svg("path", { class: "dark", d: HALF, transform: "scale(-1 1)" }),
    svg("path", { class: "rim", d: "M10-194C40-174 64-138 71-94C77-60 68-32 58-10" }),
    ...PLATES.flatMap((d) => both((flip) => svg("path", { class: "plate", d, transform: flip }))),
    ...both((flip) => svg("path", { class: "eye", d: EYE, transform: flip })),
    ...both((flip) => svg("path", { class: "pupil", d: "M38-8L43 1L38 12L34 1Z", transform: flip })),
    ...both((flip) => svg("path", { class: "brow", d: BROW, transform: flip })),
    ...both((flip) => svg("path", { class: "plate", d: "M12 30C24 24 38 24 52 32", transform: flip }))]);
}

function holding(kind, tone, x, y, size) {
  if (kind === "device") {
    return [svg("rect", { class: `held ${tone}`, x: x - size * 0.62, y: y - size, width: size * 1.24, height: size * 2, rx: size * 0.28 }),
      tone === "bad" ? svg("path", { class: "cross", d: `M${x - 3} ${y - 3}l6 6m0-6l-6 6` }) : svg("path", { class: "cross", d: `M${x - 2.5} ${y + size * 0.62}h5` })];
  }
  return [svg("circle", { class: `held ${tone}`, cx: x, cy: y, r: size }),
    tone === "bad" ? svg("path", { class: "cross", d: `M${x - 4} ${y - 4}l8 8m0-8l-8 8` }) : null];
}

/** `items`: até oito {name, note, tone, open}. Braço sem dono fica recolhido e apagado. */
function creature(width, items, mood, kind, label) {
  const narrow = width < 520;
  const high = narrow ? Math.round(width * 1.08) : Math.min(620, Math.round(width * 0.86));
  const size = Math.min(width / 640, high / 590) * (narrow ? 1.12 : 1.04);
  const [cx, cy] = [width / 2, high * 0.44];
  const [behind, front, signs] = [[], [], []];
  let floor = high; // desce até caber o nome mais baixo
  REACH.forEach(([fx, fy, aim, near], arm) => {
    const item = items[PLACE.indexOf(arm)];
    const left = arm < ARMS / 2;
    const [x, y] = [fx * width, fy * high];
    const orb = Math.max(9, 13 * size);
    const wide = item ? orb * 2.5 : orb * 1.7;
    const points = spine(cx + (arm - 3.5) * 16 * size, cy + 26 * size, x, y, aim, left ? 1 : -1, wide, item ? orb * 1.35 : 2, item ? 0.86 : 1.25);
    (near ? front : behind).push(limb(points, (near ? 21 : 18) * size, left ? 1 : -1, item ? item.tone : "idle", !near));
    if (!item) return;
    const above = arm < 1 || arm > 6; // braço que sobe: o nome vai em cima, fora do caminho dele
    const most = narrow ? 11 : 20;
    const name = [...item.name];
    const base = above ? y - wide - (item.note ? 24 : 10) : y + wide + 20;
    floor = Math.max(floor, base + (item.note ? 24 : 8));
    const anchor = Math.min(Math.max(x, 44), width - 44);
    const sign = svg("g", { class: item.open ? "sign open" : "sign" }, undefined, [...holding(kind, item.tone, x, y, orb),
      svg("text", { x: anchor, y: base }, name.length > most ? `${name.slice(0, most - 1).join("")}…` : item.name),
      item.note ? svg("text", { class: "note", x: anchor, y: base + 16 }, item.note) : null]);
    if (item.open) sign.addEventListener("click", item.open); // atalho de mouse; no teclado, a lista abaixo faz o mesmo
    signs.push(sign);
  });
  const picture = svg("svg", { viewBox: `0 0 ${width} ${floor}`, height: floor, role: "img", "aria-label": label });
  picture.append(...behind, ...front, head(cx, cy + 4 * size, size * 1.14, mood), ...signs);
  return picture;
}

const SERVICE_NOTE = { RUNNING: null, STOPPED: "parado", FAILING: "caindo" };
const byUrgency = (one, two) => (two.state === "FAILING") - (one.state === "FAILING") || (two.state === "RUNNING") - (one.state === "RUNNING");

function drawCreature({ services, mood }, width) {
  const items = [...services].sort(byUrgency);
  const held = items.slice(0, ARMS).map((item) => ({
    name: item.name, tone: (SERVICE[item.state] || UNKNOWN)[0], note: item.state in SERVICE_NOTE ? SERVICE_NOTE[item.state] : "sem medida",
    open: () => { const row = $(`s-${item.name}-auto`); row?.scrollIntoView({ block: "center" }); row?.focus(); },
  }));
  const said = items.map((item) => `${item.name}, ${(SERVICE[item.state] || UNKNOWN)[2].toLowerCase()}`).join("; ");
  const rest = items.length - held.length;
  return [creature(width, held, mood, "service", said ? `Serviços: ${said}` : "Nenhum serviço para mostrar"),
    rest > 0 ? el("p", { class: "meta", text: `E mais ${number(rest)} na lista de serviços.` }) : null];
}

// ---- medidas ------------------------------------------------------------------------------------

function vitals(node, server) {
  const part = (free, total) => (known(free) && total ? Math.round(100 - (100 * free) / total) : null);
  return { memory: part(node.mem_available_mb, node.mem_total_mb), load: server.load_percent ?? null, disk: part(node.disk_free_mb, server.disk_total_mb),
    battery: node.battery_percent ?? null, heat: node.temperature_c ?? null };
}

/** Só o que esta aba mediu desde que abriu. Falha de leitura vira buraco no traço, não linha reta. */
function trace(key, low, high) {
  const seen = samples.filter((item) => known(item[key]));
  if (seen.length < 2) return null;
  const [from, to] = [samples[0].at, samples[samples.length - 1].at];
  let [path, pen] = ["", "M"];
  for (const item of samples) {
    if (!known(item[key])) { pen = "M"; continue; }
    const x = (100 * (item.at - from)) / Math.max(1, to - from);
    const y = 30 - 28 * Math.min(1, Math.max(0, (item[key] - low) / (high - low)));
    path += `${pen}${x.toFixed(2)} ${y.toFixed(2)}`;
    pen = "L";
  }
  return svg("svg", { class: "trace", viewBox: "0 0 100 32", preserveAspectRatio: "none", "aria-hidden": "true" }, undefined, [svg("path", { d: path })]);
}

/** Medida com régua: o risco marca onde ela vira aviso. Sem medida não há régua, só a palavra. */
function meter(name, percent, value, note, limit, below, line) {
  if (!known(percent)) return el("li", {}, el("span", { class: "label", text: name }), el("span", { class: "value unknown", text: "desconhecido" }), note ? el("span", { class: "meta", text: note }) : null);
  const alert = below ? percent < limit : percent > limit;
  const fill = el("i", { class: alert ? "warn" : null });
  fill.style.width = `${Math.min(100, Math.max(0, percent))}%`;
  const mark = el("b", {});
  mark.style.left = `${limit}%`;
  return el("li", { class: alert ? "alert" : null }, el("span", { class: "label", text: name }), el("span", { class: "value", text: value }),
    line, el("div", { class: "scale", "aria-hidden": "true" }, fill, mark), el("span", { class: "meta", text: note || "" }));
}

function drawUse(node, server) {
  const now = vitals(node, server);
  const plugged = known(node.charging) ? (node.charging ? "na tomada" : "fora da tomada") : "tomada desconhecida";
  const phone = node.mobile !== false;
  const since = samples.length > 1 ? new Date(samples[0].at).toLocaleTimeString("pt-BR", { timeStyle: "short" }) : null;
  return [el("ul", { class: phone ? "meters" : "meters few" },
    meter("Memória", now.memory, `${now.memory}%`, known(now.memory) ? `${size(node.mem_available_mb)} livres` : null, 85, false, trace("memory", 0, 100)),
    meter("Processador", now.load, `${now.load}%`, known(now.load) ? plural(server.cores || 0, "núcleo", "núcleos") : server.load_note, 90, false, trace("load", 0, 100)),
    meter("Disco", now.disk, `${now.disk}%`, known(now.disk) ? `${size(node.disk_free_mb)} livres` : null, 90, false, trace("disk", 0, 100)),
    phone ? meter("Bateria", now.battery, `${now.battery}%`, plugged, 20, true, trace("battery", 0, 100)) : null,
    phone ? meter("Temperatura", now.heat, known(now.heat) ? `${number(now.heat, 1)} °C` : null, "da bateria", 42, false, trace("heat", 15, 50)) : null),
  since ? el("p", { class: "meta", text: `O traço mostra o que esta aba mediu desde as ${since}.` }) : null];
}

function drawServices(server) {
  if (!server.supported) return [empty("Nenhum serviço: este sistema não tem o supervisor do Termux.")];
  if (!server.installed) return [empty("Os serviços aparecem aqui depois de instalar o supervisor.")];
  const rows = [...server.services].sort(byUrgency).map((item) => {
    const order = (action, look) => el("button", { type: "button", id: `s-${item.name}-${action}`, class: look, "aria-label": `${ORDER[action].button} ${item.name}`, text: ORDER[action].button, on: () => orderService(item, action) });
    const time = known(item.seconds) ? `há ${span(item.seconds)}` : "";
    const next = item.enabled ? "disable" : "enable";
    return el("li", {},
      el("div", { class: "body" }, el("p", { class: "what", text: item.name }),
        el("p", { class: "meta" }, status(SERVICE[item.state] || UNKNOWN), ` ${[time, item.managed ? "criado pelo ryx" : null, item.detail].filter(Boolean).join(" · ")}`)),
      el("button", { type: "button", role: "switch", class: "switch", id: `s-${item.name}-auto`, "aria-checked": String(item.enabled), "aria-label": `Ligar ${item.name} sozinho`, text: "Liga sozinho", on: () => orderService(item, next) }),
      el("div", { class: "do" },
        el("button", { type: "button", class: "plain", text: "Registro", "aria-label": `Registro de ${item.name}`, on: () => openLog(item.name) }),
        item.state === "STOPPED" ? order("start", "main") : [order("restart"), order("stop")]));
  });
  return [rows.length ? el("ul", { class: "services" }, rows) : null,
    empty("Para hospedar um programa seu, cadastre pelo terminal:", "ryx server create --help"),
    server.tip ? el("p", { class: "meta", text: `Para o Android não encerrar o servidor: ${server.tip}.` }) : null];
}

// ---- tarefas ------------------------------------------------------------------------------------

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

const PEER_LOOK = { ONLINE: ["ok", "respondeu"], OFFLINE: ["bad", "não respondeu"] };
const peerLook = (peer) => (peer.state !== "AUTHORIZED" ? ["off", "revogado"] : PEER_LOOK[peer.presence] || ["unknown", "sem medida"]);

function drawMap(mesh, width) {
  const peers = [...mesh.peers].sort((a, b) => (a.state !== "AUTHORIZED") - (b.state !== "AUTHORIZED"));
  const held = peers.slice(0, ARMS).map((peer) => ({ name: peer.name, tone: peerLook(peer)[0], note: peerLook(peer)[1] }));
  const said = peers.map((peer) => `${peer.name}, ${peerLook(peer)[1]}`).join("; ");
  const rest = peers.length - held.length;
  const mood = !mesh.awake ? "off" : held.some((item) => item.tone === "bad") ? "warn" : "ok";
  return [creature(width, held, mood, "device", said ? `Este nó e ${plural(peers.length, "par", "pares")}: ${said}` : "Este nó, sem pares"),
    rest > 0 ? el("p", { class: "meta", text: `E mais ${number(rest)} na lista de aparelhos.` }) : null];
}

/** Abertura do mesh: quantos aparelhos há e o que este traz para o grupo. */
function drawFleet(mesh, node) {
  if (!mesh.node_id) return [el("p", { class: "say", text: "Junte outros celulares a este servidor. Primeiro ele precisa de uma identidade:" }), copyable("ryx node init --apply")];
  const active = mesh.peers.filter((peer) => peer.state === "AUTHORIZED");
  const heard = active.filter((peer) => peer.presence === "ONLINE").length;
  const line = !active.length ? "Só este aparelho, por enquanto. Um braço acende para cada celular que você parear."
    : `${plural(active.length, "aparelho pareado", "aparelhos pareados")} com este. ${heard ? `${plural(heard, "respondeu", "responderam")} na última conferência.` : "Nenhum respondeu na última conferência."}`;
  const own = [known(node.mem_total_mb) ? `${size(node.mem_total_mb)} de memória` : null, known(node.disk_free_mb) ? `${size(node.disk_free_mb)} livres no disco` : null].filter(Boolean);
  return [el("p", { class: "say", text: line }), own.length ? el("p", { class: "quiet", text: `Este traz ${own.join(" e ")}. O mesh reparte tarefas entre aparelhos; memória não soma.` }) : null,
    active.length ? copyable("ryx node check") : copyable("ryx node pair --help")];
}

function drawMesh(mesh) {
  if (!mesh.node_id) return [empty("Nenhum aparelho: este nó ainda não tem identidade.")];
  const own = el("div", { class: "own" }, el("p", { class: "meta", text: "Identidade deste nó" }), el("p", {}, el("code", { text: mesh.node_id })),
    el("p", { class: "meta" }, el("code", { text: mesh.fingerprint })));
  if (!mesh.peers.length) return [own, empty("Nenhum outro aparelho pareado.")];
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
  return [drawWaiting(mesh.waiting), own, stale ? empty("O painel não chama os pares. Para medir a presença:", "ryx node check") : null, el("ul", { class: "peers" }, cards),
    empty("Se um aparelho não responde, este comando diz em que ponto a conexão para:", "ryx node diag ID")];
}

const lines = (items) => el("ul", { class: "rows lines" }, items);

const drawAi = (ai) => [el("p", { class: "quiet", text: "Nenhuma falha troca de um para outro sozinha. O painel não faz pergunta a nenhum deles." }),
  el("ul", { class: "brains" }, ai.adapters.map((item) => {
    const [title, about, example] = BRAIN[item.name] || [item.name, "", null];
    return el("li", { class: item.chosen ? "chosen" : null }, el("div", {}, el("h2", { text: title }),
      el("p", { class: "meta" }, el("code", { text: item.name }), item.chosen ? " · em uso por padrão" : "")),
    el("div", {}, status(ADAPTER[item.state] || UNKNOWN), el("p", { text: about }), el("p", { class: "meta", text: item.detail })),
    example ? copyable(item.state === "CONFIGURATION_REQUIRED" && item.name === "colab" ? "ryx ai colab-set --help" : example) : null);
  })), empty("Para medir agora o estado de todos:", "ryx ai status")];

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

/** Os desenhos dependem da largura: refeitos quando ela ou os dados mudam. */
function paintScenes() {
  if (!latest) return;
  const room = (name) => Math.round(document.querySelector(`[data-body="${name}"]`).clientWidth);
  const { server, mesh } = latest; // seção sem leitura: o bicho dorme, e o texto ao lado diz por quê
  const services = (server.services || []).map(({ name, state }) => ({ name, state }));
  const peers = (mesh.peers || []).map(({ name, state, presence }) => ({ name, state, presence }));
  if (room("criatura")) draw("criatura", [{ services, mood: serverMood(server) }, room("criatura")], drawCreature);
  if (room("mapa")) draw("mapa", [{ peers, awake: Boolean(mesh.node_id) }, room("mapa")], drawMap);
}

function paint() {
  const { health, node, tasks, mesh, server } = latest;
  const named = { names: Object.fromEntries((mesh.peers || []).map((peer) => [peer.id, peer.name])) };
  const machine = server.status === "ok" ? server : { disk_total_mb: null, load_percent: null };
  $("t-servidor").textContent = serverTitle(server);
  draw("servidor", [server], drawServer);
  const denied = (health.capabilities || []).find((item) => item.id === "proc.loadavg" && item.state !== "SUPPORTED");
  draw("consumo", [node, { ...machine, load_note: denied?.evidence }, { samples: samples.length }], drawUse);
  draw("servicos", [server], drawServices);
  draw("resumo", [health], drawSummary);
  draw("recentes", [tasks, named], drawRecent);
  draw("tarefas", [tasks, named, { state: filter }], drawTasks);
  draw("saida", [latest.outbox, named], drawOutbox);
  draw("frota", [mesh, node.status === "ok" ? node : {}], drawFleet);
  draw("pares", [mesh], drawMesh);
  draw("ia", [latest.ai], drawAi);
  draw("checagens", [health], drawChecks);
  draw("capacidades", [health], drawCapabilities);
  draw("limites", [latest.policy], drawPolicy);
  draw("rotinas", [latest.routines], drawRoutines);
  draw("modulos", [latest.modules], drawModules);
  draw("plataforma", [latest.platform], drawPlatform);
  draw("efeitos", [latest.gates], drawGates);
  paintScenes();
  paintLog();
  const open = (tasks.counts && (tasks.counts.QUEUED || 0) + (tasks.counts.RUNNING || 0)) || 0;
  badge("n-tarefas", open, "", plural(open, "aberta", "abertas"));
  const falling = (server.services || []).filter((item) => item.state === "FAILING").length;
  badge("n-servidor", falling, "bad", plural(falling, "serviço caindo", "serviços caindo"));
  const waiting = (mesh.waiting || []).length;
  badge("n-mesh", waiting, "warn", plural(waiting, "decisão esperando você", "decisões esperando você"));
  const wrong = (health.checks || []).filter((check) => check.status !== "ok");
  badge("n-sistema", wrong.length, wrong.some((check) => check.status === "fail") ? "bad" : "warn", plural(wrong.length, "aviso", "avisos"));
}

function show(state) {
  csrf = state.csrf;
  latest = state;
  const measured = Date.parse(state.health?.measured_at) || Date.now();
  if (!samples.length || measured > samples[samples.length - 1].at) { // medida repetida não vira ponto novo
    samples.push({ at: measured, ...vitals(state.node, state.server) });
    if (samples.length > HISTORY) samples.shift();
  }
  paint();
  for (const item of document.querySelectorAll("time[data-relative]")) item.textContent = relative(new Date(item.dateTime));
  $("versao").textContent = `ryx ${state.version}`;
  lastSeen = new Date();
  $("medido").textContent = `Lido às ${lastSeen.toLocaleTimeString("pt-BR")}`;
}

/** A aba fica no endereço: recarregar e o botão de voltar funcionam. */
function route() {
  const name = location.hash.slice(1).replace("geral", "servidor") || "servidor";
  if (!VIEWS.includes(name)) return;
  for (const view of VIEWS) $(`v-${view}`).hidden = view !== name;
  for (const link of document.querySelectorAll(".tabs a, .parts a")) {
    const inside = PARTS.includes(name) && link.hash === "#sistema" && link.closest(".tabs");
    if (link.hash === `#${name}` || inside) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  window.scrollTo(0, 0);
  paintScenes();
  if (latest && name === "registro") paintLog();
}

// ---- busca --------------------------------------------------------------------------------------

const plain = (text) => text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

/** Páginas e serviços abrem; comando só é copiado. */
function targets() {
  const pages = PAGES.map(([id, title]) => ({ title, about: "Página", go: () => { location.hash = id; } }));
  const items = (latest?.server.services || []).map((item) => ({ title: item.name, about: `Registro do serviço, ${(SERVICE[item.state] || UNKNOWN)[2].toLowerCase()}`, go: () => openLog(item.name) }));
  return [...pages, ...items, ...(commands || []).map((item) => ({ title: item.command, about: item.help || "", copy: true }))];
}

function paintSearch() {
  const words = plain($("termo").value).split(/\s+/).filter(Boolean);
  const found = targets().filter((item) => words.every((word) => plain(`${item.title} ${item.about}`).includes(word)));
  $("achados").replaceChildren(...found.slice(0, FOUND).map((item) => {
    const about = el("span", { class: "meta", text: item.about });
    return el("li", {}, el("button", { type: "button", on: async () => {
      if (!item.copy) { $("busca").close(); item.go(); return; }
      try {
        await navigator.clipboard.writeText(item.title);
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
    show(await ask("/api/state"));
    if (byHand || $("aviso").dataset.offline) notice("");
  } catch (error) {
    if (!(error instanceof PanelError)) throw error;
    if (lastSeen) {
      notice(`${error.message} O que está na tela é das ${lastSeen.toLocaleTimeString("pt-BR")} e pode ter mudado.`, true, true);
    } else {
      notice(error.message, true, true);
      $("t-servidor").textContent = "Estado do servidor desconhecido";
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

$("atualizar").addEventListener("click", () => refresh(true));
$("voltar").addEventListener("click", () => $("confirma").close());
$("confirmar").addEventListener("click", confirmPending);
$("confirma").addEventListener("close", () => { pending = null; });
$("buscar").addEventListener("click", openSearch);
$("termo").addEventListener("input", paintSearch);
$("busca").addEventListener("keydown", searchKeys);
$("busca").addEventListener("click", (event) => { if (event.target === $("busca")) $("busca").close(); });
$("achar").addEventListener("input", () => { needle = $("achar").value.trim(); if (latest) paintLog(); });
document.addEventListener("keydown", (event) => {
  if (event.key !== "/" || event.ctrlKey || event.altKey || event.metaKey || document.querySelector("dialog[open]") || event.target.closest("input")) return;
  event.preventDefault();
  openSearch();
});
window.addEventListener("hashchange", route);
const scenes = new ResizeObserver(paintScenes);
for (const scene of document.querySelectorAll(".scene")) scenes.observe(scene);
const idle = () => { if (!document.hidden && !document.querySelector("dialog[open]")) refresh(); };
document.addEventListener("visibilitychange", idle);
setInterval(idle, REFRESH_MS);
route();
refresh();
