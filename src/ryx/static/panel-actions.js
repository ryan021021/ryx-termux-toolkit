"use strict";
// A lista de ações: o formulário, a simulação, a confirmação e a execução.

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
