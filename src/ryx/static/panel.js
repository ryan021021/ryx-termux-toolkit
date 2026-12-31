"use strict";
// Todo texto entra por textContent: nome de par, erro de tarefa e linha de log são dados, nunca HTML.
// Valor null quer dizer "não medido" e vira "desconhecido"; nunca zero, nunca vazio.
// Ação é sempre uma da lista que o servidor manda: a página nunca monta um comando.

const REFRESH_MS = 30000;
const PULSE_MS = 4000;
const RENEW_MS = 5000;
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
  UNAVAILABLE: ["off", "–", "Ninguém no ar"],
  CONFIGURATION_REQUIRED: ["warn", "!", "Falta configurar"],
};
const BRAIN = {
  rules: ["Regras fixas", "Responde aqui mesmo, sem modelo e sem rede. Só entende pedidos do tipo TAREFA ARQUIVO."],
  mesh: ["Outro aparelho seu", "Um celular ou computador do seu mesh empresta a IA dele."],
  llama: ["Modelo neste aparelho", "Fala com o llama-server que você ligar. Nada sai daqui."],
  colab: ["Seu Google Colab", "Usa o modelo que você ligou no notebook. O pedido sai do aparelho pelo seu túnel."],
  grok: ["Grok", "Modelo da xAI, com a sua chave. O pedido sai do aparelho e é cobrado por uso."],
  claude: ["Claude Code", "Usa a sua conta. O pedido sai do aparelho e gasta crédito, até o teto por pergunta."],
};
const FACT_PROFILE = { personal: "Pessoal", worker: "Trabalho (worker)", dedicated: "Dedicado" };

const $ = (id) => document.getElementById(id);
const VIEWS = ["inicio", "servicos", "sempre", "projetos", "arquivos", "processos", "backups", "loja", "contas", "agentes", "bots", "ia", "mesh", "tarefas", "sistema", "registro", "acoes", "politicas", "compatibilidade"];
const PAGES = [["inicio", "Início"], ["servicos", "Serviços"], ["sempre", "Sempre ligado"], ["projetos", "Projetos"], ["arquivos", "Arquivos"], ["processos", "Processos"], ["backups", "Backups"], ["loja", "Loja de apps"], ["contas", "Contas de IA"], ["agentes", "Agentes de IA"], ["bots", "Bots do Telegram"], ["ia", "Conversa com a IA"], ["mesh", "Aparelhos do mesh"], ["tarefas", "Tarefas"], ["sistema", "Checagens"], ["registro", "Registro"], ["acoes", "Todas as ações"], ["politicas", "Políticas"], ["compatibilidade", "Compatibilidade"]];
const GROUPS = { servidor: ["servicos", "sempre", "projetos", "arquivos", "processos", "backups"], loja: ["loja"], ia: ["contas", "agentes", "bots", "ia"], rede: ["mesh", "tarefas"], sistema: ["sistema", "registro", "acoes", "politicas", "compatibilidade"] };
const OLD = { geral: "inicio", servidor: "inicio" }; // endereço guardado de antes continua abrindo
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
let visiting = false; // aberto por outro aparelho da rede, e não na tela deste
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
const brainName = (name) => {
  const item = (latest?.ai?.adapters || []).find((one) => one.name === name);
  return (BRAIN[name] || [item?.label || String(name || "").replace(/^conta:/, "")])[0];
};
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

/** O jeito antigo vem primeiro: dentro do app Android, o novo não responde. */
async function copyText(text, near) {
  const box = el("textarea", { class: "hide", readonly: true, "aria-hidden": "true" });
  box.value = text;
  near.after(box); // dentro da janela aberta: fora dela nada recebe foco
  box.select();
  const done = document.execCommand("copy");
  box.remove();
  near.focus();
  if (!done) await navigator.clipboard.writeText(text);
}

function copyButton(text, look) {
  const button = el("button", { type: "button", class: look, text: "Copiar", "aria-label": `Copiar ${text}`, on: async () => {
    try {
      await copyText(text, button);
      button.textContent = "Copiado";
    } catch {
      button.textContent = "Selecione e copie";
    }
    setTimeout(() => { button.textContent = "Copiar"; }, 2000);
  } });
  return button;
}
const copyable = (text) => el("div", { class: "copy" }, command(text), copyButton(text));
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

/** Curva entre `low` e `high`. Leitura que falhou vira buraco, não linha reta. */
function chart(points, key, name, tone, limit, low = 0, high = 100, said = (value) => `${number(value, 1)}%`) {
  const [from, to] = [points[0].at, points[points.length - 1].at];
  const place = (item) => (100 * (item.at - from)) / Math.max(1, to - from);
  const height = (value) => 100 - (100 * (value - low)) / Math.max(0.001, high - low);
  let [line, area, start, last] = ["", "", null, null];
  const close = () => { if (start !== null) area += `L${last.toFixed(2)} 100L${start.toFixed(2)} 100Z`; start = null; };
  for (const item of points) {
    if (!known(item[key])) { close(); continue; }
    const at = `${place(item).toFixed(2)} ${height(item[key]).toFixed(2)}`;
    line += `${start === null ? "M" : "L"}${at}`;
    area += `${start === null ? "M" : "L"}${at}`;
    if (start === null) start = place(item);
    last = place(item);
  }
  close();
  const cursor = svg("path", { class: "cursor", d: "" });
  const picture = svg("svg", { class: `chart ${tone}`, viewBox: "0 0 100 100", preserveAspectRatio: "none", role: "img", "aria-label": `${name} desde as ${clock(from)}` }, undefined, [
    ...[25, 50, 75].map((y) => svg("path", { class: "grid", d: `M0 ${y}H100` })),
    known(limit) ? svg("path", { class: "limit", d: `M0 ${height(limit)}H100` }) : null,
    svg("path", { class: "area", d: area }), svg("path", { class: "line", d: line }), cursor]);
  const now = el("span", { class: "meta", text: `até ${clock(to)}` });
  picture.addEventListener("pointermove", (event) => {
    const box = picture.getBoundingClientRect();
    const where = from + ((event.clientX - box.left) / box.width) * (to - from);
    const near = points.reduce((best, item) => (Math.abs(item.at - where) < Math.abs(best.at - where) ? item : best));
    cursor.setAttribute("d", `M${place(near).toFixed(2)} 0V100`);
    now.textContent = `${clock(near.at)}: ${known(near[key]) ? said(near[key]) : "sem medida"}`;
  });
  picture.addEventListener("pointerleave", () => { cursor.setAttribute("d", ""); now.textContent = `até ${clock(to)}`; });
  return [picture, el("div", { class: "axis" }, el("span", { class: "meta", text: `desde ${clock(from)}` }), now)];
}

function drawLive(now) {
  const seen = (key) => pulses.map((item) => item[key]).filter(known);
  const one = (key, name, tone, note, limit) => {
    const values = seen(key);
    const value = now[key];
    return el("figure", {}, el("figcaption", {}, el("span", { class: "label", text: name }),
      known(value) ? el("span", { class: `big ${known(limit) && value > limit ? "warn" : ""}`, text: `${number(value)}%` }) : el("span", { class: "unknown", text: values.length || pulses.length > 1 ? "desconhecido" : "medindo…" }),
      el("span", { class: "meta", text: [note, values.length > 1 ? `de ${number(Math.min(...values))}% a ${number(Math.max(...values))}%` : null].filter(Boolean).join(" · ") })),
    ...chart(pulses, key, name, tone, limit));
  };
  return [one("memory", "Memória", "main", known(now.free) ? `${size(now.free)} livres de ${size(now.total)}` : null, 85),
    one("cpu", "Processador", "cold", now.only ? "só o Termux; o Android esconde o resto" : null, null)];
}

/** Medidor em arco. O risco marca onde a medida vira aviso; sem medida não há arco, só a palavra. */
function ring(name, percent, value, note, limit, below) {
  const alert = known(percent) && (below ? percent < limit : percent > limit);
  const arc = (part, look) => svg("path", { class: look, d: "M20 84A44 44 0 1 1 80 84", pathLength: "100", "stroke-dasharray": `${part} 200` });
  const angle = ((-223 + (266 * limit) / 100) * Math.PI) / 180;
  const at = (far) => `${(50 + far * Math.cos(angle)).toFixed(1)} ${(52 + far * Math.sin(angle)).toFixed(1)}`;
  return el("li", { class: alert ? "alert" : null },
    svg("svg", { viewBox: "0 0 100 92", "aria-hidden": "true" }, undefined, [arc(100, "rail"), known(percent) ? arc(Math.min(100, Math.max(0, percent)), "fill") : null, known(percent) ? svg("path", { class: "tick-mark", d: `M${at(38)}L${at(50)}` }) : null]),
    el("span", { class: known(percent) ? "value" : "unknown", text: known(percent) ? value : "sem medida" }),
    el("span", { class: "label", text: name }), el("span", { class: "meta", text: note || "" }));
}

function drawUse(node, server) {
  const disk = share(node.disk_free_mb, server.disk_total_mb);
  const memory = share(node.mem_available_mb, node.mem_total_mb);
  const plugged = known(node.charging) ? (node.charging ? "na tomada" : "fora da tomada") : "tomada desconhecida";
  const heat = node.temperature_c;
  const phone = node.mobile !== false;
  return [el("ul", {},
    phone ? ring("Bateria", node.battery_percent, `${node.battery_percent}%`, plugged, 20, true) : null,
    ring("Memória", memory, `${memory}%`, known(memory) ? `${size(node.mem_available_mb)} livres` : null, 85),
    ring("Disco", disk, `${disk}%`, known(disk) ? `${size(node.disk_free_mb)} livres` : null, 90),
    phone ? ring("Temperatura", known(heat) ? (100 * (heat - 15)) / 40 : null, known(heat) ? `${number(heat, 1)}°` : null, "da bateria", 67.5) : null)];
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

/** Quanto o serviço usa agora. Muda a cada pulso, sem redesenhar a lista. */
const using = (name) => {
  const found = pulse?.services?.[name];
  return found ? ` · ${size(found.memory_mb)} de memória, ${number(found.cpu_percent, 1)}% do processador` : "";
};
const uses = (name) => el("span", { "data-uses": name, text: using(name) });

function drawServices(server) {
  if (!server.supported) return [empty("Nenhum serviço: este sistema não tem o supervisor do Termux.")];
  if (!server.installed) return [empty("Os serviços aparecem aqui depois de instalar o supervisor.")];
  const rows = [...server.services].sort(byUrgency).map((item) => {
    const order = (action, look) => el("button", { type: "button", id: `s-${item.name}-${action}`, class: look, "aria-label": `${ORDER[action].button} ${item.name}`, text: ORDER[action].button, on: () => orderService(item, action) });
    const time = known(item.seconds) ? `há ${span(item.seconds)}` : "";
    const next = item.enabled ? "disable" : "enable";
    return el("li", {},
      el("div", { class: "body" }, el("p", { class: "what", text: item.name }),
        el("p", { class: "meta" }, status(SERVICE[item.state] || UNKNOWN), ` ${[time, item.managed ? "criado pelo ryx" : null, item.detail].filter(Boolean).join(" · ")}`, uses(item.name))),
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
      el("p", { class: "why", text: `${item.name} perdeu a liberação “${item.kind}” daqui: a gravada não corresponde mais a este par.` }),
      queued ? el("p", { class: "meta", text: queued }) : null,
      item.can_renew ? doing("node.grant", "Liberar de novo", { peer: item.peer, kind: item.kind })
        : el("p", { class: "meta", text: "Este tipo de tarefa não pode ser liberado nesta versão do ryx." }));
  });
  return el("div", {}, el("h2", { text: "Esperando sua decisão" }), el("ul", { class: "rows waiting" }, rows));
}

const lines = (items) => el("ul", { class: "rows lines" }, items);

// ---- conversa -----------------------------------------------------------------------------------

const SETUP = { colab: "ryx ai colab-set --help", grok: "ryx ai grok-set --apply --yes" };

const canTalk = (item) => known(item) && item.state !== "CONFIGURATION_REQUIRED" && item.state !== "DISABLED";

function drawAi(ai, now) {
  return [el("div", { class: "brains", role: "radiogroup", "aria-label": "Quem responde" }, ai.adapters.map((item) => {
    const about = (BRAIN[item.name] || ["", item.external ? "Sua conta. O pedido sai do aparelho." : "Roda aqui, sem internet."])[1];
    return el("button", { type: "button", role: "radio", id: `q-${item.name}`, "aria-checked": String(item.name === now.chosen), on: () => { chosen = item.name; paint(); } },
      el("span", { class: "what", text: BRAIN[item.name] ? brainName(item.name) : item.label }), item.state === null ? status(["info", "·", "Configurado"]) : status(ADAPTER[item.state] || UNKNOWN), el("span", { class: "meta", text: about }));
  })),
  el("p", { class: "meta" }, "Nenhuma falha troca de um para outro sozinha. ", el("a", { href: "#contas", text: "Ligar outra conta" })),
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
      try { await copyText(code, button); button.textContent = "Copiado"; } catch { button.textContent = "Selecione e copie"; }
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
    const who = mine ? "Você" : brainName(item.adapter);
    return el("li", { class: item.role }, el("p", { class: "meta", text: [who, item.note].filter(Boolean).join(" · ") }), ...(mine || item.role === "error" ? [el("p", { text: item.text })] : spoken(item.text)));
  });
  if (now.busy) rows.push(el("li", { class: "assistant" }, el("p", { class: "meta", text: brainName(now.busy) }), el("p", { class: "quiet", text: "Escrevendo…" })));
  return [el("ol", { class: "talking" }, rows)];
}

function paintTalk() {
  const before = drawn.conversa;
  draw("conversa", [talk], drawTalk);
  if (before !== drawn.conversa) $("falas").scrollTop = $("falas").scrollHeight;
  const item = (latest?.ai.adapters || []).find((one) => one.name === chosen);
  $("enviar").disabled = Boolean(talk.busy) || !canTalk(item);
  $("l-sair").hidden = !item?.external;
  $("d-sair").textContent = item?.external && !["mesh", "colab"].includes(chosen) ? "O pedido pode sair do aparelho e gastar a minha conta" : "O pedido pode sair do aparelho";
  $("l-pesado").hidden = !item || item.external || chosen === "rules"; // todo modelo que roda aqui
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

// ---- ações --------------------------------------------------------------------------------------

const HIDDEN = {
  "agents.try": { id: "agents.try", title: "Testar o agente", about: "Roda uma vez e mostra a resposta, sem guardar nada.", writes: true, fields: [] },
  "tasks.show": { id: "tasks.show", title: "Tarefa", about: "Histórico e resultado.", writes: false, fields: [{ name: "task" }] },
};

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
}

/** Sem campo para preencher, já roda (ou já simula). `ready`: a ficha que chamou já tem tudo. */
async function openAction(id, preset = {}, ready = false) {
  if (!catalog || catalog.status !== "ok") await loadActions();
  const item = HIDDEN[id] || (catalog.items || []).find((one) => one.id === id);
  if (!item) { notice(catalog.detail || "Essa ação está com o módulo desligado neste aparelho.", true); return; }
  act = { item, given: { ...preset }, job: null, error: "", ready };
  showAction();
  if (ready || item.fields.every((one) => act.given[one.name])) launch();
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
  const value = act.given[field.name] || field.start || "";
  return entry({ ...field, id, value });
}

/** Um campo de formulário, igual em toda a página. */
function entry(field) {
  const props = { id: field.id, name: field.name, required: !field.optional };
  const box = field.options
    ? el("select", props, field.optional ? el("option", { value: "", text: field.none || "Do jeito padrão" }) : null, field.options.map((one) => el("option", { value: one.value, text: one.text, selected: field.value === one.value })))
    : field.long ? el("textarea", { ...props, rows: 4, maxlength: 3000, placeholder: field.hint, text: field.value || "" })
      : el("input", { ...props, type: field.secret ? "password" : "text", maxlength: field.secret ? 2000 : 200, value: field.value, placeholder: field.hint, autocomplete: field.secret ? "new-password" : "off", autocapitalize: "none", spellcheck: "false" });
  const none = field.options && !field.options.length && !field.optional;
  return el("div", { class: "field" }, el("label", { for: field.id, text: field.optional && !field.quiet ? `${field.label} (se quiser)` : field.label }),
    none ? el("p", { class: "why", text: "Nada para escolher ainda." }) : box, field.about ? el("p", { class: "meta", text: field.about }) : null);
}

function paintAction() {
  const { item, job, error } = act;
  const running = job?.state === "RUNNING";
  const planned = job && job.mode === "simulate" && job.state === "DONE" && act.given;
  $("parar").hidden = !running;
  const again = job && job.mode === "simulate" && job.state === "FAILED" && act.given && item.fields.length && !act.ready;
  $("fazer").hidden = Boolean(job) && !planned && !again;
  $("fazer").disabled = !job && item.fields.some((field) => !field.optional && field.options && !field.options.length);
  $("fazer").className = planned && item.danger ? "danger" : "main";
  $("fazer").textContent = again ? "Mudar a resposta" : planned ? "Fazer agora" : item.writes ? "Simular" : "Rodar";
  const body = $("corpo-acao");
  if (job && LOGINS.includes(item.id) && job.state === "RUNNING") {
    $("fazer").hidden = true;
    const seen = job.mode + job.link + (job.lines || []).join("\n");
    if (act.seen !== seen) body.replaceChildren(...drawLogin(job)); // redesenhar à toa engoliria o toque em Copiar
    act.seen = seen;
    return;
  }
  if (!job) {
    body.replaceChildren(...item.fields.map(fieldRow), ...(error ? [el("p", { class: "why bad", text: error })] : []));
    return;
  }
  const said = planned ? el("p", { class: "why", text: "Nada foi feito ainda. É isto que vai acontecer:" })
    : el("p", {}, status(JOB[job.state] || UNKNOWN), ` ${job.mode === "simulate" ? "simulação, " : ""}em ${span(job.seconds)}`);
  const old = body.querySelector("pre");
  const stick = !old || old.scrollTop + old.clientHeight >= old.scrollHeight - 8;
  const output = el("pre", { tabindex: "0", "aria-label": "Saída" }, el("code", { text: (job.lines || []).join("\n") || (running ? "…" : "Sem saída.") }));
  const kept = old?.scrollTop || 0;
  const opened = job.mode === "apply" && job.state === "DONE" && ["store.start", "store.serve"].includes(item.id) && appLink(act.given.app);
  body.replaceChildren(said, ...(opened ? [opened] : []), output, el("p", { class: "meta" }, "O mesmo que ", command(`${job.command}${job.mode === "read" ? "" : " --apply --yes"}`)));
  output.scrollTop = stick ? output.scrollHeight : kept;
}

const LOGINS = ["accounts.login", "accounts.code"];

/** O endereço e o código que o programa mostrou, prontos para tocar. O login é no site dele. */
function drawLogin(job) {
  const said = job.mode === "simulate" ? "" : (job.lines || []).join("\n");
  const site = job.mode === "simulate" ? null : job.link;
  const [code] = /\b[A-Z0-9]{4}-[A-Z0-9]{4,5}\b/.exec(said) || [];
  if (!site) return [el("p", { class: "say", text: "Abrindo o login…" }), said ? el("pre", {}, el("code", { text: said })) : null].filter(Boolean);
  const page = el("a", { class: "press main", href: site, target: "_blank", rel: "noreferrer", text: "Abrir a página do login" });
  return [code ? el("p", { text: "1. Copie este código" }) : null, code ? el("p", { class: "once", text: code }) : null, code ? copyButton(code, "main") : null,
    el("p", { text: code ? "2. Abra a página, entre na sua conta e cole o código" : "Abra a página e entre na sua conta" }),
    page, el("p", { class: "meta", text: `Abre ${page.host}` }),
    el("p", { class: "quiet", text: `Depois volte aqui: a tela avisa quando a conta ligar.${code ? " Só cole o código se foi você que começou." : ""}` })].filter(Boolean);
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
  // Entrar numa conta não apaga nem troca nada: a simulação passou, o login abre sem outra pergunta.
  if (LOGINS.includes(mine.item.id) && mine.given && mine.job.mode === "simulate" && mine.job.plan && mine === act && $("acao").open) { launch(mine.job.plan); return; }
  loadJobs();
  if (mine.job.mode === "apply" && mine.given) {
    if (!$("acao").open) notice(`${mine.item.title}: ${JOB[mine.job.state][2].toLowerCase()}.`, mine.job.state === "FAILED");
    if (mine.job.state === "DONE" && mine.ready) $("ficha").close();
    if (mine.job.state === "DONE" && LOGINS.includes(mine.item.id) && mine === act && $("acao").open) { $("acao").close(); notice("Conta ligada."); }
    refresh();
    loadActions();
    if (packages) packages.page = 0;
    loadHub();
  }
}

/** Texto de várias linhas mantém as quebras: cada fonte de um agente é uma linha. */
const tidy = (field, box) => (box?.value || "").trim().replace(field.long ? /[^\S\n]+/g : /\s+/g, " ");

function submitAction(event) {
  event.preventDefault();
  if ($("fazer").hidden || $("fazer").disabled) return;
  $("fazer").disabled = true;
  if (act.job && act.job.state === "FAILED") { act.job = null; paintAction(); return; }
  if (act.job) { launch(act.job.plan); return; }
  for (const field of act.item.fields) act.given[field.name] = tidy(field, $(`campo-${field.name}`));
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
