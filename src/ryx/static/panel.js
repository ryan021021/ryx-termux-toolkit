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
