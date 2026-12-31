"use strict";
// Todo texto entra por textContent: nome de par, erro de tarefa e linha de log são dados, nunca HTML.
// Valor null quer dizer "não medido" e vira "desconhecido"; nunca zero, nunca vazio.
// Ação é sempre uma da lista que o servidor manda: a página nunca monta um comando.

const REFRESH_MS = 30000;
const PULSE_MS = 4000;
const JOB_MS = 600;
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
const JOB = {
  RUNNING: ["info", "▸", "Rodando"],
  DONE: ["ok", "✓", "Pronto"],
  FAILED: ["warn", "!", "Terminou com problema"],
  STOPPED: ["off", "–", "Parada"],
};
const ADAPTER = {
  HEALTHY: ["ok", "✓", "Pronto"],
  DISABLED: ["off", "–", "Desligado"],
  CONFIGURATION_REQUIRED: ["warn", "!", "Falta configurar"],
};
const BRAIN = {
  rules: ["Regras fixas", "Responde aqui mesmo, sem modelo e sem rede. Só entende pedidos do tipo TAREFA ARQUIVO.", 'ryx ai propose "checksum config.toml"'],
  llama: ["Modelo neste aparelho", "Fala com o llama-server que você ligar. Nada sai daqui.", 'ryx ai ask "sua pergunta" --adapter llama'],
  colab: ["Seu Google Colab", "Usa o modelo que você ligou no notebook. O pedido sai do aparelho pelo seu túnel.", "ryx ai chat --adapter colab --share"],
  grok: ["Grok", "Modelo da xAI, com a sua chave. O pedido sai do aparelho e é cobrado por uso.", "ryx ai chat --adapter grok --share"],
  claude: ["Claude Code", "Usa a sua conta. O pedido sai do aparelho e gasta crédito, até o teto por pergunta.", 'ryx ai ask "sua pergunta" --adapter claude --share'],
};
const FACT_PROFILE = { personal: "Pessoal", worker: "Trabalho (worker)", dedicated: "Dedicado" };

const $ = (id) => document.getElementById(id);
const VIEWS = ["servidor", "servicos", "loja", "agentes", "bots", "tarefas", "mesh", "ia", "acoes", "processos", "backups", "sistema", "politicas", "compatibilidade", "registro"];
const PAGES = [["servidor", "Servidor"], ["servicos", "Serviços"], ["loja", "Loja de apps"], ["agentes", "Agentes de IA"], ["bots", "Bots: Telegram e Grok"], ["tarefas", "Tarefas"], ["mesh", "Mesh"], ["ia", "Conversa com a IA"], ["acoes", "Ações"], ["processos", "Processos"], ["backups", "Backups"], ["sistema", "Checagens"], ["politicas", "Políticas"], ["compatibilidade", "Compatibilidade"], ["registro", "Registro"]];
const PARTS = ["sistema", "politicas", "compatibilidade"]; // três páginas dentro da aba Sistema
const FILTERS = [["", "Todas"], ["QUEUED", "Na fila"], ["RUNNING", "Rodando"], ["SUCCEEDED", "Concluídas"], ["FAILED", "Com falha"], ["CANCELLED", "Canceladas"]];
const RECENT = 5;
const TOP = 6;
const PULSES = 720; // uma hora, no ritmo de uma aba aberta
const FOUND = 40;
const drawn = {};
const pulses = [];
let latest = null;
let filter = "";
let needle = "";
let csrf = "";
let loading = false;
let lastSeen = null;
let pending = null;
let commands = null;
let catalog = null;
let jobs = [];
let act = null; // a ação aberta no diálogo
let talk = { busy: null, messages: [] };
let chosen = ""; // quem responde na conversa
let wanted = ""; // filtro da lista de ações
let pulse = null;
let shop = null; // a vitrine da loja
let crew = null; // agentes, modelos prontos e programas de IA
let bots = null;
let picked = ""; // categoria aberta na loja
let sought = ""; // busca da loja
let packages = null; // achados fora da vitrine
let installer = null; // convite do navegador para instalar o app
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
      : [el("p", { class: "quiet", text: server.mobile_only ? "Só nos dados móveis, ninguém entra por SSH. Ligue o Wi-Fi do celular." : "Endereço na rede desconhecido." })];
  return [el("p", { class: "say", text: `${count}${up}${boot}` }), ...enter];
}

const byUrgency = (one, two) => (two.state === "FAILING") - (one.state === "FAILING") || (two.state === "RUNNING") - (one.state === "RUNNING");

// ---- medidas ------------------------------------------------------------------------------------

const share = (free, total) => (known(free) && total ? Math.round(100 - (100 * free) / total) : null);
const clock = (at, seconds) => new Date(at).toLocaleTimeString("pt-BR", { timeStyle: seconds ? "medium" : "short" });

/** Curva de 0 a 100. Leitura que falhou vira buraco, não linha reta. */
function chart(key, name, tone, limit) {
  const [from, to] = [pulses[0].at, pulses[pulses.length - 1].at];
  const place = (item) => (100 * (item.at - from)) / Math.max(1, to - from);
  let [line, area, start, last] = ["", "", null, null];
  const close = () => { if (start !== null) area += `L${last.toFixed(2)} 100L${start.toFixed(2)} 100Z`; start = null; };
  for (const item of pulses) {
    if (!known(item[key])) { close(); continue; }
    const at = `${place(item).toFixed(2)} ${(100 - item[key]).toFixed(2)}`;
    line += `${start === null ? "M" : "L"}${at}`;
    area += `${start === null ? "M" : "L"}${at}`;
    if (start === null) start = place(item);
    last = place(item);
  }
  close();
  const cursor = svg("path", { class: "cursor", d: "" });
  const picture = svg("svg", { class: `chart ${tone}`, viewBox: "0 0 100 100", preserveAspectRatio: "none", role: "img", "aria-label": `${name} desde as ${clock(from)}` }, undefined, [
    ...[25, 50, 75].map((y) => svg("path", { class: "grid", d: `M0 ${y}H100` })),
    known(limit) ? svg("path", { class: "limit", d: `M0 ${100 - limit}H100` }) : null,
    svg("path", { class: "area", d: area }), svg("path", { class: "line", d: line }), cursor]);
  const said = el("span", { class: "meta", text: `até ${clock(to, true)}` });
  picture.addEventListener("pointermove", (event) => {
    const box = picture.getBoundingClientRect();
    const where = from + ((event.clientX - box.left) / box.width) * (to - from);
    const near = pulses.reduce((best, item) => (Math.abs(item.at - where) < Math.abs(best.at - where) ? item : best));
    cursor.setAttribute("d", `M${place(near).toFixed(2)} 0V100`);
    said.textContent = `${clock(near.at, true)}: ${known(near[key]) ? `${number(near[key], 1)}%` : "sem medida"}`;
  });
  picture.addEventListener("pointerleave", () => { cursor.setAttribute("d", ""); said.textContent = `até ${clock(to, true)}`; });
  return [picture, el("div", { class: "axis" }, el("span", { class: "meta", text: `desde ${clock(from, true)}` }), said)];
}

function drawLive(now) {
  const seen = (key) => pulses.map((item) => item[key]).filter(known);
  const one = (key, name, tone, note, limit) => {
    const values = seen(key);
    const value = now[key];
    return el("figure", {}, el("figcaption", {}, el("span", { class: "label", text: name }),
      known(value) ? el("span", { class: `big ${known(limit) && value > limit ? "warn" : ""}`, text: `${number(value)}%` }) : el("span", { class: "unknown", text: values.length || pulses.length > 1 ? "desconhecido" : "medindo…" }),
      el("span", { class: "meta", text: [note, values.length > 1 ? `de ${number(Math.min(...values))}% a ${number(Math.max(...values))}%` : null].filter(Boolean).join(" · ") })),
    ...chart(key, name, tone, limit));
  };
  return [one("memory", "Memória", "main", known(now.free) ? `${size(now.free)} livres de ${size(now.total)}` : null, 85),
    one("cpu", "Processador", "cold", now.only ? "só o Termux; o Android esconde o resto" : null, null)];
}

/** Medida com régua: o risco marca onde ela vira aviso. Sem medida não há régua, só a palavra. */
function meter(name, percent, value, note, limit, below) {
  if (!known(percent)) return el("li", {}, el("span", { class: "label", text: name }), el("span", { class: "unknown", text: "desconhecido" }), note ? el("span", { class: "meta", text: note }) : null);
  const alert = below ? percent < limit : percent > limit;
  const fill = el("i", { class: alert ? "warn" : null });
  fill.style.width = `${Math.min(100, Math.max(0, percent))}%`;
  const mark = el("b", {});
  mark.style.left = `${limit}%`;
  return el("li", { class: alert ? "alert" : null }, el("span", { class: "label", text: name }), el("span", { class: "value", text: value }),
    el("div", { class: "scale", "aria-hidden": "true" }, fill, mark), el("span", { class: "meta", text: note || "" }));
}

function drawUse(node, server) {
  const disk = share(node.disk_free_mb, server.disk_total_mb);
  const plugged = known(node.charging) ? (node.charging ? "na tomada" : "fora da tomada") : "tomada desconhecida";
  const phone = node.mobile !== false;
  const heat = node.temperature_c;
  return [el("ul", { class: "meters" },
    phone ? meter("Bateria", node.battery_percent, `${node.battery_percent}%`, plugged, 20, true) : null,
    phone ? meter("Temperatura", heat, known(heat) ? `${number(heat, 1)} °C` : null, "da bateria", 42, false) : null,
    meter("Disco", disk, `${disk}%`, known(disk) ? `${size(node.disk_free_mb)} livres de ${size(server.disk_total_mb)}` : null, 90, false),
    known(server.load_percent) ? meter("Carga total", server.load_percent, `${server.load_percent}%`, plural(server.cores || 0, "núcleo", "núcleos"), 90, false) : null),
  known(server.uptime_s) ? el("p", { class: "meta", text: `Aparelho ligado há ${span(server.uptime_s)}.` }) : null];
}

// ---- processos ----------------------------------------------------------------------------------

function drawProcesses(now, full) {
  if (!now.processes) return [empty("Este sistema não deixa listar os processos.")];
  const rows = full ? now.processes : now.processes.slice(0, TOP);
  const top = Math.max(1, ...now.processes.map((item) => item.memory_mb));
  const bar = (part, tone) => { const fill = el("i", { class: tone }); fill.style.width = `${Math.min(100, part)}%`; return el("span", { class: "bar", "aria-hidden": "true" }, fill); };
  return [el("table", { class: full ? "procs" : "procs short" },
    el("thead", {}, el("tr", {}, ["Programa", "CPU", "Memória", ...(full ? ["Ligado há", "PID"] : [])].map((text) => el("th", { scope: "col", text })))),
    el("tbody", {}, rows.map((item) => el("tr", {}, el("th", { scope: "row", text: item.name }),
      el("td", {}, el("span", { text: known(item.cpu_percent) ? `${number(item.cpu_percent, 1)}%` : "medindo" }), bar(item.cpu_percent || 0, "cold")),
      el("td", {}, el("span", { text: size(item.memory_mb) }), bar((100 * item.memory_mb) / top, null)),
      full ? [el("td", { text: known(item.seconds) ? span(item.seconds) : "desconhecido" }), el("td", { text: String(item.pid) })] : null)))),
  full ? el("p", { class: "meta", text: `${plural(now.process_count, "processo", "processos")}${now.only_termux ? " do Termux. O Android esconde os dos outros apps" : ""}. O nome aparece sem os argumentos, que podem ter senha.` }) : null];
}

// ---- serviços -----------------------------------------------------------------------------------

function drawAfloat(server) {
  if (!server.supported) return [empty("Este sistema não tem o supervisor do Termux.")];
  if (!server.installed) return [empty("Aparecem aqui depois de instalar o supervisor.")];
  if (!server.services.length) return [empty("Nenhum serviço cadastrado.")];
  return [el("ul", { class: "lamps" }, [...server.services].sort(byUrgency).map((item) => {
    const [tone, mark, label] = SERVICE[item.state] || UNKNOWN;
    return el("li", {}, el("button", { type: "button", class: tone, "aria-label": `${item.name}: ${label}. Abrir registro`, on: () => openLog(item.name) },
      el("span", { class: "mark", "aria-hidden": "true", text: mark }), el("span", { class: "what", text: item.name }),
      el("span", { class: "meta", text: known(item.seconds) && item.state === "RUNNING" ? span(item.seconds) : label.toLowerCase() })));
  }))];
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
    empty("Para hospedar um programa seu, cadastre pelo terminal. Isto não tem botão de propósito: quem tomasse a página poderia rodar qualquer coisa.", "ryx server create --help"),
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
        el("button", { type: "button", class: "plain", text: task.has_result ? "Ver resultado" : "Ver tudo", on: () => openAction("tasks.show", { task: task.id }) })) : null),
    full && task.can_cancel
      ? el("button", { type: "button", id: `c-${task.id}`, "aria-label": `Cancelar a tarefa ${task.id}`, text: "Cancelar", on: () => simulate(task) })
      : null));
}

const noTasks = () => el("div", { class: "empty" }, el("p", { class: "quiet", text: "Nenhuma tarefa ainda." }), doing("tasks.submit", "Criar a primeira"));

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
  return [outbox.counts.PENDING ? el("div", { class: "empty" }, el("p", { class: "quiet", text: "O reenvio não é automático." }), doing("node.sync", "Tentar de novo")) : null,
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
      item.can_renew ? doing("node.grant", "Liberar de novo", { peer: item.peer, kind: item.kind })
        : el("p", { class: "meta", text: "Este tipo de tarefa não pode ser liberado nesta versão do ryx." }));
  });
  return el("div", {}, el("h2", { text: "Esperando sua decisão" }), el("ul", { class: "rows waiting" }, rows));
}

/** Abertura do mesh: quantos aparelhos há e o que este traz para o grupo. */
function drawFleet(mesh, node) {
  if (!mesh.node_id) return [el("p", { class: "say", text: "Junte outros celulares a este servidor. Primeiro ele precisa de uma identidade." }), doing("node.init", "Criar identidade")];
  const active = mesh.peers.filter((peer) => peer.state === "AUTHORIZED");
  const heard = active.filter((peer) => peer.presence === "ONLINE").length;
  const line = !active.length ? "Só este aparelho, por enquanto. Pareie os outros celulares para dividir as tarefas entre eles."
    : `${plural(active.length, "aparelho pareado", "aparelhos pareados")} com este. ${heard ? `${plural(heard, "respondeu", "responderam")} na última conferência.` : "Nenhum respondeu na última conferência."}`;
  const own = [known(node.mem_total_mb) ? `${size(node.mem_total_mb)} de memória` : null, known(node.disk_free_mb) ? `${size(node.disk_free_mb)} livres no disco` : null].filter(Boolean);
  return [el("p", { class: "say", text: line }), own.length ? el("p", { class: "quiet", text: `Este traz ${own.join(" e ")}. O mesh reparte tarefas entre aparelhos; memória não soma.` }) : null,
    el("p", { class: "quiet", text: "Parear é no terminal, porque você precisa comparar a impressão digital na tela dos dois:" }), copyable("ryx node pair --help")];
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
        line("Id", el("code", { text: peer.id }))),
      revoked ? null : el("div", { class: "orders" }, doing("node.diag", "Testar conexão", { peer: peer.id }), doing("node.grant", "Liberar tarefa", { peer: peer.id }), doing("node.revoke", "Revogar", { peer: peer.id })));
  });
  return [drawWaiting(mesh.waiting), own, el("ul", { class: "peers" }, cards)];
}

const lines = (items) => el("ul", { class: "rows lines" }, items);

// ---- conversa -----------------------------------------------------------------------------------

const SETUP = { colab: "ryx ai colab-set --help", grok: "ryx ai grok-set --apply --yes" };

const canTalk = (item) => known(item) && item.state !== "CONFIGURATION_REQUIRED" && item.state !== "DISABLED";

function drawAi(ai, now) {
  return [el("div", { class: "brains", role: "radiogroup", "aria-label": "Quem responde" }, ai.adapters.map((item) => {
    const [title, about] = BRAIN[item.name] || [item.name, ""];
    return el("button", { type: "button", role: "radio", id: `q-${item.name}`, "aria-checked": String(item.name === now.chosen), on: () => { chosen = item.name; paint(); } },
      el("span", { class: "what", text: title }), item.state === null ? status(["info", "·", "Configurado"]) : status(ADAPTER[item.state] || UNKNOWN), el("span", { class: "meta", text: about }));
  })),
  el("p", { class: "meta", text: "Nenhuma falha troca de um para outro sozinha." }),
  ...ai.adapters.filter((item) => item.name === now.chosen && !canTalk(item)).map((item) => el("div", { class: "empty" }, el("p", { class: "why", text: item.detail }),
    SETUP[item.name] ? copyable(SETUP[item.name]) : null))];
}

/** Texto do modelo é dado: só separa bloco de código, nunca vira HTML. */
function spoken(text) {
  return text.split("```").map((part, at) => {
    if (!part.trim()) return null;
    if (at % 2 === 0) return el("p", { text: part.trim() });
    const code = part.replace(/^[\w+-]*\n/, "").trimEnd();
    const button = el("button", { type: "button", class: "plain", text: "Copiar", on: async () => {
      try { await navigator.clipboard.writeText(code); button.textContent = "Copiado"; } catch { button.textContent = "Selecione e copie"; }
    } });
    return el("div", { class: "code" }, button, el("pre", {}, el("code", { text: code })));
  });
}

function drawTalk(now) {
  if (!now.messages.length) {
    return [el("div", { class: "empty" }, el("p", { class: "say", text: "Pergunte alguma coisa." }),
      el("p", { class: "quiet", text: "Escolha quem responde. A conversa fica só na memória e some quando o painel fecha." }))];
  }
  const rows = now.messages.map((item) => {
    const mine = item.role === "user" || item.role === "unanswered";
    const who = mine ? "Você" : (BRAIN[item.adapter] || [item.adapter])[0];
    return el("li", { class: item.role }, el("p", { class: "meta", text: [who, item.note].filter(Boolean).join(" · ") }), ...(mine || item.role === "error" ? [el("p", { text: item.text })] : spoken(item.text)));
  });
  if (now.busy) rows.push(el("li", { class: "assistant" }, el("p", { class: "meta", text: (BRAIN[now.busy] || [now.busy])[0] }), el("p", { class: "quiet", text: "Escrevendo…" })));
  return [el("ol", { class: "talking" }, rows)];
}

function paintTalk() {
  const before = drawn.conversa;
  draw("conversa", [talk], drawTalk);
  if (before !== drawn.conversa) $("falas").scrollTop = $("falas").scrollHeight;
  const item = (latest?.ai.adapters || []).find((one) => one.name === chosen);
  $("enviar").disabled = Boolean(talk.busy) || !canTalk(item);
  $("l-sair").hidden = !item?.external;
  $("d-sair").textContent = ["claude", "grok"].includes(chosen) ? "O pedido pode sair do aparelho e gastar a minha conta" : "O pedido pode sair do aparelho";
  $("l-pesado").hidden = chosen !== "llama";
  $("limpar").hidden = !talk.messages.length;
}

async function watchTalk() {
  try {
    talk = await ask("/api/chat");
  } catch (error) {
    talk = { ...talk, busy: null };
    notice(error.message, true);
  }
  paintTalk();
  if (talk.busy) setTimeout(watchTalk, 1000);
}

async function send(event) {
  event.preventDefault();
  const text = $("texto").value.trim();
  if (!text || $("enviar").disabled) return;
  $("enviar").disabled = true;
  try {
    talk = await ask("/api/chat/send", { adapter: chosen, text, share: $("sair").checked && !$("l-sair").hidden ? "yes" : "no", heavy: $("pesado").checked && !$("l-pesado").hidden ? "yes" : "no" });
    $("texto").value = "";
  } catch (error) {
    notice(error.message, true);
  }
  paintTalk();
  if (talk.busy) setTimeout(watchTalk, 700);
}

// ---- backups ------------------------------------------------------------------------------------

function drawBackups(backups) {
  if (!backups.items.length) return [el("div", { class: "empty" }, el("p", { class: "quiet", text: "Nenhum backup ainda." }), doing("backup.create", "Fazer o primeiro"))];
  return [el("ul", { class: "rows" }, backups.items.map((item, at) => el("li", {}, el("div", { class: "row two" },
    el("div", { class: "body" }, el("p", { class: "what", text: item.name }), el("p", { class: "meta" }, when(item.at), ` · ${number(Math.max(1, item.bytes / 1024))} KB${at >= backups.keep ? " · sai na próxima limpeza" : ""}`)),
    doing("backup.verify", "Conferir", { archive: item.name }))))),
  el("p", { class: "meta", text: `A limpeza deixa os ${number(backups.keep)} mais novos. Restaurar é no terminal, porque pode escrever por cima de arquivos:` }), copyable("ryx backup restore --help")];
}

// ---- loja ---------------------------------------------------------------------------------------

const TONES = ["ok", "info", "warn", "text", "bad"];
const tile = (name, at) => el("span", { class: `tile ${TONES[at % TONES.length]}`, "aria-hidden": "true", text: name.replace(/[^\p{L}\p{N}]/gu, "").slice(0, 2) });

function appCard(item, at, ready) {
  const up = item.service === "RUNNING";
  const said = item.installed === null ? `${number(item.mb)} MB` : item.installed ? (up ? "no ar" : "instalado") : `${number(item.mb)} MB`;
  const buttons = !ready ? [] : !item.installed ? [doing("store.install", "Instalar", { app: item.id })]
    : [up ? el("a", { class: "press main", href: item.url, target: "_blank", rel: "noreferrer", text: "Abrir" }) : null,
      item.url && !up ? doing("store.serve", "Pôr no ar", { app: item.id }, "main") : null,
      item.service ? el("button", { type: "button", class: "plain", text: "Registro", on: () => openLog(item.id) }) : null,
      item.service ? null : doing("store.remove", "Desinstalar", { app: item.id }, "plain")];
  return el("li", {}, tile(item.name, at),
    el("div", { class: "body" }, el("p", { class: "what", text: item.name }), el("p", { class: "meta", text: item.about })),
    el("p", { class: `size ${up ? "ok" : ""}`, text: said }),
    item.note && item.installed ? el("p", { class: "note meta", text: item.note }) : null,
    item.start && item.installed ? el("p", { class: "note" }, el("span", { class: "meta", text: "No terminal: " }), command(item.start)) : null,
    buttons.length ? el("div", { class: "orders" }, buttons) : null);
}

function drawShop(list, now) {
  const groups = [...new Set(list.items.map((item) => item.group))];
  const words = plain(now.sought).split(/\s+/).filter(Boolean);
  const mine = list.items.filter((item) => item.installed);
  const pick = (name, count) => el("button", { type: "button", id: `g-${name || "tudo"}`, "aria-pressed": String(name === now.picked), on: () => { picked = name; paintHub(); } }, `${name || "Tudo"} `, el("b", { text: number(count) }));
  const fits = (item) => words.every((word) => plain(`${item.name} ${item.id} ${item.about} ${item.group}`).includes(word)) && (!now.picked || (now.picked === "Instalados" ? item.installed : item.group === now.picked));
  const found = list.items.filter(fits);
  return [list.ready ? null : el("p", { class: "banner", text: "Aqui é só a vitrine: instalar funciona no Termux do celular." }),
    el("div", { class: "filters", role: "group", "aria-label": "Categorias" }, pick("", list.items.length), mine.length ? pick("Instalados", mine.length) : null, groups.map((name) => pick(name, list.items.filter((item) => item.group === name).length))),
    ...groups.map((name, at) => {
      const items = found.filter((item) => item.group === name);
      return items.length ? el("section", {}, el("h2", { text: name }), el("ul", { class: "apps" }, items.map((item) => appCard(item, at, list.ready)))) : null;
    }),
    found.length ? null : el("p", { class: "quiet", text: "Nada na vitrine com esse nome." })];
}

function drawPackages(now) {
  if (now.error) return [el("p", { class: "quiet", text: now.error })];
  if (!now.items) return [];
  if (!now.items.length) return [el("p", { class: "quiet", text: "E nenhum pacote do Termux com esse nome." })];
  return [el("section", {}, el("h2", { text: "Todos os pacotes do Termux" }), el("ul", { class: "rows lines" }, now.items.map((item) => el("li", {},
    el("span", { class: "what", text: item.id }), el("p", { class: "meta", text: item.about }),
    item.installed ? status(["ok", "✓", "Instalado"]) : doing("store.install", "Instalar", { app: item.id })))))];
}

let typing = 0;
function searchShop() {
  sought = $("achar-app").value.trim();
  packages = null;
  paintHub();
  clearTimeout(typing);
  if (sought.length < 2 || !shop?.ready) return;
  typing = setTimeout(async () => {
    const asked = sought;
    let found;
    try { found = await ask(`/api/store/search?text=${encodeURIComponent(asked)}`); } catch (error) { found = { error: error.message }; }
    if (asked === sought) { packages = found; paintHub(); }
  }, 450);
}

// ---- agentes ------------------------------------------------------------------------------------

const brainName = (name) => (BRAIN[name] || [name])[0];
const every = (minutes) => (minutes % 1440 === 0 ? (minutes === 1440 ? "todo dia" : `a cada ${plural(minutes / 1440, "dia", "dias")}`) : minutes % 60 === 0 ? (minutes === 60 ? "de hora em hora" : `a cada ${number(minutes / 60)} horas`) : `a cada ${number(minutes)} min`);

const answer = (item) => el("div", { class: `answer ${item.ok ? "" : "error"}` }, el("p", { class: "meta" }, when(item.at), item.ok ? "" : " · falhou"), ...spoken(item.text || ""));

function drawCrew(list) {
  const up = list.service === "RUNNING";
  if (!list.items.length) return [el("p", { class: "say", text: "Nenhum agente ainda. Escolha um pronto aqui embaixo: em um minuto ele está trabalhando." })];
  return [up ? el("p", {}, status(["ok", "✓", "No ar neste celular"])) : el("div", { class: "banner" }, el("p", { text: "Os agentes estão criados, mas ninguém está de pé para rodar na hora marcada." }), doing("agents.serve", "Pôr no ar", {}, "main")),
    el("ul", { class: "crew" }, list.items.map((item) => {
      const [last, ...older] = item.history;
      return el("li", {},
        el("div", { class: "title" }, el("h3", { text: item.name }), status(item.enabled ? ["ok", "✓", "Ligado"] : ["off", "–", "Pausado"])),
        el("p", { class: "meta" }, `${brainName(item.brain)} · ${every(item.every)} · ${number(item.today)} de ${number(item.daily)} hoje`, item.next_run && up ? [" · próxima ", when(item.next_run)] : null, item.telegram ? " · avisa no Telegram" : null),
        last ? answer(last) : el("p", { class: "quiet", text: "Ainda não rodou." }),
        el("div", { class: "orders" }, doing("agents.once", "Rodar agora", { name: item.name }), item.enabled ? doing("agents.pause", "Pausar", { name: item.name }, "plain") : doing("agents.resume", "Voltar a rodar", { name: item.name }, "plain"), doing("agents.remove", "Apagar", { name: item.name }, "plain")),
        el("details", { "data-key": item.name }, el("summary", { id: `a-${item.name}`, text: older.length ? `Pedido e ${plural(older.length, "resposta antiga", "respostas antigas")}` : "Ver o pedido" }), el("p", { class: "why", text: item.task }), older.map(answer)));
    }))];
}

const drawTemplates = (list) => [el("ul", { class: "acts" }, list.templates.map((item, at) => el("li", {}, el("button", { type: "button", on: () => openAction("agents.create", { template: item.id, name: item.id }) },
  tile(item.name, at), el("span", { class: "what", text: item.name }), el("span", { class: "meta", text: item.about })))))];

function drawTools(list) {
  const rows = [...list.tools].sort((one, two) => two.found - one.found).map((item) => {
    const [, app] = /^ryx store install (\S+)/.exec(item.install) || [];
    return el("li", {}, el("span", { class: "what", text: item.name }),
      el("div", { class: "meta" }, el("p", { text: `${item.about} Conta: ${item.account}.` }), el("p", {}, item.found ? "Abra no terminal com " : app ? "" : "Instalar: ", item.found ? command(item.command) : app ? null : command(item.install))),
      item.found ? status(["ok", "✓", "Instalado"]) : app ? doing("store.install", "Instalar", { app }) : status(["off", "–", "Não instalado"]));
  });
  return [lines(rows), el("p", { class: "meta", text: "Instalado quer dizer que o programa existe aqui. Entrar na conta é com você, dentro de cada um." })];
}

// ---- bots ---------------------------------------------------------------------------------------

function step(done, title, text, ...rest) {
  return el("li", { class: done ? "done" : null }, el("span", { class: "mark", role: "img", "aria-label": done ? "feito" : "falta", text: done ? "✓" : "○" }), el("div", {}, el("p", { class: "what", text: title }), el("p", { class: "meta", text }), ...rest));
}

function drawTelegram(now) {
  const up = now.service === "RUNNING";
  return [el("ol", { class: "steps" },
    step(now.configured, "Ligar ao seu Telegram", now.configured ? "Token guardado neste celular." : "Crie o bot com o @BotFather e rode no Termux. O token é digitado lá, nunca aqui.", now.configured ? null : copyable("ryx bot setup --apply --yes")),
    step(up, "Pôr no ar", up ? "De pé neste celular. Volta sozinho se cair." : "Vira serviço e responde mesmo com o computador desligado.", up || !now.configured ? null : doing("bot.serve", "Pôr no ar", {}, "main")),
    step(Boolean(now.brain), "Dar uma IA a ele", now.brain ? `${brainName(now.brain)} responde as mensagens sem barra, até ${number(now.daily)} por dia.` : "Sem IA, o bot só entende os comandos, como /estado e /servicos.",
      el("div", { class: "orders" }, doing("bot.brain", now.brain ? "Trocar a IA" : "Escolher a IA"), now.brain ? doing("bot.off", "Tirar a IA", {}, "plain") : null)))];
}

function drawGrok(now) {
  if (!now.grok) return [el("p", { class: "say", text: "Desligado, até você pôr a sua chave da xAI." }),
    el("p", { class: "quiet", text: "Crie a chave em console.x.ai e rode no Termux. A xAI cobra por uso; o ryx para em 50 perguntas por dia, e você pode mudar." }), copyable("ryx ai grok-set --apply --yes")];
  const { model, today, daily } = now.grok;
  return [el("ul", { class: "meters" }, meter("Perguntas hoje", Math.round((100 * today) / daily), number(today), `de ${number(daily)}, que é o teto`, 90, false)),
    el("p", { class: "meta" }, "Modelo ", el("code", { text: model })),
    el("div", { class: "orders" }, el("button", { type: "button", class: "main", text: "Conversar com o Grok", on: () => { chosen = "grok"; location.hash = "ia"; paint(); } })),
    el("p", { class: "meta" }, "Para tirar a chave: ", command("ryx ai grok-remove --apply --yes"))];
}

const drawBrains = (ai) => [lines(ai.adapters.filter((item) => item.name !== "rules").map((item) => el("li", {}, el("span", { class: "what", text: brainName(item.name) }),
  el("p", { class: "meta", text: (BRAIN[item.name] || ["", ""])[1] }), item.state === null ? status(["info", "·", "Configurado"]) : status(ADAPTER[item.state] || UNKNOWN))))];

// ---- abertura e app -----------------------------------------------------------------------------

function drawDoors(hub, now) {
  const door = (id, title, text) => {
    const icon = document.querySelector(`.tabs a[href="#${id}"] svg`).cloneNode(true);
    return el("a", { href: `#${id}` }, icon, el("span", { class: "what", text: title }), el("span", { class: "meta", text }));
  };
  return [door("loja", "Loja", `${number(hub.apps)} apps na vitrine`),
    door("agentes", "Agentes", hub.agents ? `${number(hub.agents_on)} de ${number(hub.agents)} ligados` : "Crie o primeiro"),
    door("bots", "Bots", hub.bot ? "Telegram configurado" : "Ligue ao Telegram"),
    door("ia", "Conversa", now.busy ? "Continue de onde parou" : "Pergunte a uma IA")];
}

const drawApp = () => [el("p", { class: "quiet", text: "Deixe o painel sempre no ar, entre uma vez pelo Termux e ponha o ícone na tela inicial. Depois é só tocar nele." }),
  el("ol", { class: "steps" },
    step(false, "Deixar no ar", "O painel vira serviço deste celular.", doing("app.install", "Deixar no ar", {}, "main")),
    step(false, "Entrar pela primeira vez", "Rode no Termux: ele abre o navegador já dentro.", copyable("ryx app open --browser")),
    step(false, "Pôr na tela inicial", "No Chrome, toque em Instalar o app, ou no menu e em Adicionar à tela inicial."))];

function paintHub() {
  if (shop) draw("loja", [shop, { picked, sought }], drawShop);
  draw("achados-loja", [packages || {}], drawPackages);
  if (crew) { draw("agentes", [crew], drawCrew); draw("modelos", [crew], drawTemplates); draw("programas", [crew], drawTools); }
  if (bots) { draw("telegram", [bots], drawTelegram); draw("grok", [bots], drawGrok); }
}

/** Só busca o que a seção aberta mostra. */
async function loadHub() {
  const [path, keep] = { "#loja": ["/api/store", (found) => { shop = found; }], "#agentes": ["/api/agents", (found) => { crew = found; }], "#bots": ["/api/bots", (found) => { bots = found; }] }[location.hash] || [];
  if (!path) return;
  try { keep({ status: "ok", ...(await ask(path)) }); } catch (error) { keep({ status: "error", detail: error.message }); }
  paintHub();
}

// ---- ações --------------------------------------------------------------------------------------

const HIDDEN = { "tasks.show": { id: "tasks.show", title: "Tarefa", about: "Histórico e resultado.", writes: false, fields: [{ name: "task" }] } };

const doing = (id, text, preset, look) => el("button", { type: "button", class: look, text, on: () => openAction(id, preset) });

function drawActions(list, now) {
  const words = plain(now.wanted).split(/\s+/).filter(Boolean);
  const found = list.items.filter((item) => words.every((word) => plain(`${item.title} ${item.about} ${item.group}`).includes(word)));
  if (!found.length) return [empty("Nenhuma ação com esse nome.")];
  return [...new Set(found.map((item) => item.group))].map((group) => el("div", { class: "group" }, el("h2", { text: group }),
    el("ul", { class: "acts" }, found.filter((item) => item.group === group).map((item) => el("li", {},
      el("button", { type: "button", class: item.danger ? "danger-text" : null, on: () => openAction(item.id) }, el("span", { class: "what", text: item.title }), el("span", { class: "meta", text: item.about })))))));
}

function drawJobs(list) {
  if (!list.items.length) return [empty("Nenhuma ação rodou desde que o painel abriu.")];
  return [el("ul", { class: "jobs" }, list.items.map((job) => el("li", {}, el("button", { type: "button", on: () => openJob(job) },
    status(JOB[job.state] || UNKNOWN), el("span", { class: "what", text: job.title }), el("span", { class: "meta", text: job.mode === "simulate" ? "simulação" : span(job.seconds) })))))];
}

async function loadActions() {
  try {
    catalog = { status: "ok", ...(await ask("/api/actions")) };
  } catch (error) {
    catalog = { status: "error", detail: error.message };
  }
  paintActions();
}

async function loadJobs() {
  try {
    jobs = (await ask("/api/jobs")).items;
  } catch {
    return; // o aviso de painel fora do ar já aparece pela leitura principal
  }
  paintActions();
}

function paintActions() {
  if (catalog) draw("acoes", [catalog, { wanted }], drawActions);
  draw("execucoes", [{ items: jobs }], drawJobs);
  draw("feitas", [{ items: jobs.slice(0, TOP) }], drawJobs);
  const busy = jobs.filter((job) => job.state === "RUNNING");
  $("rodando").hidden = !busy.length;
  $("rodando").textContent = busy.length === 1 ? `Rodando: ${busy[0].title}` : `${busy.length} ações rodando`;
  badge("n-acoes", busy.length, "", plural(busy.length, "rodando", "rodando"));
}

/** Sem campo para preencher, já roda (ou já simula). */
async function openAction(id, preset = {}) {
  if (!catalog || catalog.status !== "ok") await loadActions();
  const item = HIDDEN[id] || (catalog.items || []).find((one) => one.id === id);
  if (!item) { notice(catalog.detail || "Essa ação está com o módulo desligado neste aparelho.", true); return; }
  act = { item, given: { ...preset }, job: null, error: "" };
  showAction();
  if (item.fields.every((one) => act.given[one.name])) launch();
}

function openJob(job) {
  const item = HIDDEN[job.action] || (catalog?.items || []).find((one) => one.id === job.action) || { id: job.action, title: job.title, about: "", writes: job.mode !== "read", fields: [] };
  act = { item, given: null, job, error: "" };
  showAction();
  watchJob(act);
}

function showAction() {
  $("t-acao").textContent = act.item.title;
  $("sobre-acao").textContent = act.item.about;
  paintAction();
  if (!$("acao").open) $("acao").showModal();
}

function fieldRow(field) {
  const id = `campo-${field.name}`;
  const box = field.options
    ? el("select", { id, name: field.name, required: true }, field.options.map((one) => el("option", { value: one.value, text: one.text, selected: act.given[field.name] === one.value })))
    : field.long ? el("textarea", { id, name: field.name, rows: 5, required: true, maxlength: 1000, text: act.given[field.name] || "" })
    : el("input", { id, name: field.name, type: "text", required: true, maxlength: 200, value: act.given[field.name] || field.start || "", autocomplete: "off", autocapitalize: "none", spellcheck: "false" });
  const none = field.options && !field.options.length;
  return el("div", { class: "field" }, el("label", { for: id, text: field.label }), none ? el("p", { class: "why", text: "Nada para escolher ainda." }) : box);
}

function paintAction() {
  const { item, job, error } = act;
  const running = job?.state === "RUNNING";
  const planned = job && job.mode === "simulate" && job.state === "DONE" && act.given;
  $("parar").hidden = !running;
  const again = job && job.mode === "simulate" && job.state === "FAILED" && act.given && item.fields.length;
  $("fazer").hidden = Boolean(job) && !planned && !again;
  $("fazer").disabled = !job && item.fields.some((field) => field.options && !field.options.length);
  $("fazer").className = planned && item.danger ? "danger" : "main";
  $("fazer").textContent = again ? "Mudar a resposta" : planned ? "Fazer agora" : item.writes ? "Simular" : "Rodar";
  const body = $("corpo-acao");
  if (!job) {
    body.replaceChildren(...item.fields.map(fieldRow), ...(error ? [el("p", { class: "why bad", text: error })] : []));
    return;
  }
  const said = planned ? el("p", { class: "why", text: "Nada foi feito ainda. É isto que vai acontecer:" })
    : el("p", {}, status(JOB[job.state] || UNKNOWN), ` ${job.mode === "simulate" ? "simulação" : ""} ${span(job.seconds)}`);
  const old = body.querySelector("pre");
  const stick = !old || old.scrollTop + old.clientHeight >= old.scrollHeight - 8;
  const output = el("pre", { tabindex: "0", "aria-label": "Saída" }, el("code", { text: (job.lines || []).join("\n") || (running ? "…" : "Sem saída.") }));
  const kept = old?.scrollTop || 0;
  body.replaceChildren(said, output, el("p", { class: "meta" }, "O mesmo que ", command(`${job.command}${job.mode === "read" ? "" : " --apply --yes"}`)));
  output.scrollTop = stick ? output.scrollHeight : kept;
}

async function launch(plan) {
  const mine = act;
  try {
    mine.job = await ask("/api/run", { action: mine.item.id, ...mine.given, ...(plan ? { plan } : {}) });
    mine.error = "";
  } catch (error) {
    mine.error = error.message;
    if (!mine.item.fields.length || plan) notice(`Não deu certo: ${error.message}`, true);
    if (mine === act) { if (plan) $("acao").close(); else paintAction(); }
    return;
  }
  if (mine === act) paintAction();
  loadJobs();
  watchJob(mine);
}

/** Acompanha até terminar, mesmo com o diálogo fechado. */
async function watchJob(mine) {
  try {
    mine.job = await ask(`/api/jobs?id=${mine.job.id}`);
  } catch (error) {
    notice(error.message, true);
    return;
  }
  if (mine === act && $("acao").open) paintAction();
  if (mine.job.state === "RUNNING") { setTimeout(() => watchJob(mine), JOB_MS); return; }
  loadJobs();
  if (mine.job.mode === "apply" && mine.given) {
    if (!$("acao").open) notice(`${mine.item.title}: ${JOB[mine.job.state][2].toLowerCase()}.`, mine.job.state === "FAILED");
    refresh();
    loadActions();
    loadHub();
  }
}

function submitAction(event) {
  event.preventDefault();
  if ($("fazer").hidden || $("fazer").disabled) return;
  $("fazer").disabled = true;
  if (act.job && act.job.state === "FAILED") { act.job = null; paintAction(); return; }
  if (act.job) { launch(act.job.plan); return; }
  for (const field of act.item.fields) act.given[field.name] = $(`campo-${field.name}`)?.value.trim().replace(/\s+/g, " ") || "";
  launch();
}

async function stopJob() {
  $("parar").disabled = true;
  try {
    act.job = await ask("/api/jobs/stop", { id: act.job.id });
    paintAction();
  } catch (error) {
    notice(error.message, true);
  }
  $("parar").disabled = false;
}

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

function paint() {
  const { health, node, tasks, mesh, server } = latest;
  const named = { names: Object.fromEntries((mesh.peers || []).map((peer) => [peer.id, peer.name])) };
  const machine = server.status === "ok" ? server : { disk_total_mb: null, load_percent: null };
  $("t-servidor").textContent = serverTitle(server);
  draw("servidor", [server], drawServer);
  draw("consumo", [node, machine], drawUse);
  draw("noar", [server], drawAfloat);
  draw("servicos", [server], drawServices);
  draw("resumo", [health], drawSummary);
  draw("recentes", [tasks, named], drawRecent);
  draw("tarefas", [tasks, named, { state: filter }], drawTasks);
  draw("saida", [latest.outbox, named], drawOutbox);
  draw("frota", [mesh, node.status === "ok" ? node : {}], drawFleet);
  draw("pares", [mesh], drawMesh);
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
  paintLog();
  draw("portas", [latest.hub, { busy: talk.messages.length }], drawDoors);
  draw("app", [], drawApp);
  draw("cerebros", [latest.ai], drawBrains);
  const open = (tasks.counts && (tasks.counts.QUEUED || 0) + (tasks.counts.RUNNING || 0)) || 0;
  badge("n-tarefas", open, "", plural(open, "aberta", "abertas"));
  const falling = (server.services || []).filter((item) => item.state === "FAILING").length;
  badge("n-servicos", falling, "bad", plural(falling, "serviço caindo", "serviços caindo"));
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
  const name = location.hash.slice(1).replace("geral", "servidor") || "servidor";
  if (!VIEWS.includes(name)) return;
  for (const view of VIEWS) $(`v-${view}`).hidden = view !== name;
  for (const link of document.querySelectorAll(".tabs a, .parts a, #menu a")) {
    const inside = PARTS.includes(name) && link.hash === "#sistema" && !link.closest(".parts");
    if (link.hash === `#${name}` || inside) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  const extra = document.querySelector(".tabs .extra[aria-current]");
  if (extra) $("mais").setAttribute("aria-current", "page");
  else $("mais").removeAttribute("aria-current");
  window.scrollTo(0, 0);
  if (name === "processos") paintPulse();
  if (latest && name === "registro") paintLog();
  loadHub();
  if ($("menu").open) $("menu").close();
}

// ---- busca --------------------------------------------------------------------------------------

const plain = (text) => text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

/** Página, ação e serviço abrem; comando só é copiado. */
function targets() {
  const pages = PAGES.map(([id, title]) => ({ title, about: "Página", go: () => { location.hash = id; } }));
  const items = (latest?.server.services || []).map((item) => ({ title: item.name, about: `Registro do serviço, ${(SERVICE[item.state] || UNKNOWN)[2].toLowerCase()}`, go: () => openLog(item.name) }));
  const acts = (catalog?.items || []).map((item) => ({ title: item.title, about: item.about, go: () => openAction(item.id) }));
  return [...acts, ...pages, ...items, ...(commands || []).map((item) => ({ title: item.command, about: item.help || "", copy: true }))];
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
    show(await ask("/api/state"));
    loadHub();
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
  if (event.key !== "/" || event.ctrlKey || event.altKey || event.metaKey || document.querySelector("dialog[open]") || event.target.closest("input, textarea, select")) return;
  event.preventDefault();
  openSearch();
});
$("achar-app").addEventListener("input", searchShop);
window.addEventListener("beforeinstallprompt", (event) => { event.preventDefault(); installer = event; $("instalar").hidden = false; });
window.addEventListener("appinstalled", () => { installer = null; $("instalar").hidden = true; });
$("instalar").addEventListener("click", () => { installer?.prompt(); installer = null; $("instalar").hidden = true; });
$("achar-acao").addEventListener("input", () => { wanted = $("achar-acao").value; paintActions(); });
$("corpo-acao").addEventListener("submit", submitAction);
$("parar").addEventListener("click", stopJob);
$("fechar").addEventListener("click", () => $("acao").close());
$("rodando").addEventListener("click", () => { const busy = jobs.find((job) => job.state === "RUNNING"); if (busy) openJob(busy); });
$("mais").addEventListener("click", () => $("menu").showModal());
$("menu").addEventListener("click", (event) => { if (event.target === $("menu") || event.target.closest("a")) $("menu").close(); });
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
for (const button of document.querySelectorAll("[data-do]")) button.addEventListener("click", () => openAction(button.dataset.do));
window.addEventListener("hashchange", route);
const idle = () => { if (!document.hidden && !document.querySelector("dialog[open]")) refresh(); };
document.addEventListener("visibilitychange", () => { idle(); if (!document.hidden) beat(); });
setInterval(idle, REFRESH_MS);
setInterval(() => { if (!document.hidden) beat(); }, PULSE_MS);
route();
paintBackground();
beat();
refresh().then(() => { loadActions(); loadJobs(); watchTalk(); });
