"use strict";
// A pintura de tudo e a partida. Carrega por último: é o único que roda código ao abrir.

// ---- app ----------------------------------------------------------------------------------------

const drawApp = () => [el("p", { class: "quiet", text: "Deixe o painel sempre no ar, entre uma vez pelo Termux e ponha o ícone na tela inicial. Depois é só tocar nele." }),
  el("ol", { class: "steps" },
    step(false, "Deixar no ar", "O painel vira serviço deste celular.", doing("app.install", "Deixar no ar", {}, "main")),
    step(false, "Entrar pela primeira vez", "Rode no Termux: ele abre o navegador já dentro.", copyable("ryx app open --browser")),
    step(false, "Pôr na tela inicial", "No Chrome, toque em Instalar o app, ou no menu e em Adicionar à tela inicial."))];

// ---- pintura e leitura --------------------------------------------------------------------------

function paintFiles() {
  if (!shelves) return;
  const open = shelves.status === "ok" ? shelves.shelves : [];
  $("estantes").replaceChildren(...open.map((item) => el("button", { type: "button", "aria-pressed": String(item.id === where.shelf), title: item.about, text: item.title, on: () => goFolder(item.id, "") })));
  const parts = where.path ? where.path.split("/") : [];
  const title = open.find((item) => item.id === where.shelf)?.title || "";
  $("trilha").replaceChildren(press(title, () => goFolder(where.shelf, ""), "plain"), ...parts.map((name, at) => press(`/ ${name}`, () => goFolder(where.shelf, parts.slice(0, at + 1).join("/")), "plain")));
  for (const id of ["nova-pasta", "novo-texto", "enviar-arquivo"]) $(id).disabled = !folder?.writable;
  draw("arquivos", [shelves.status === "ok" ? folder || { status: "none" } : shelves, shelves.limits || {}], drawFiles);
  draw("lixeira", [shelves], (now) => drawTrash(now.trash));
}

function paintHub() {
  if (shop) {
    draw("atualizar", [{ ready: Boolean(shop.ready), auto: shop.auto, ...(updates || {}) }], drawUpdates);
    draw("conjuntos", [shop.status === "ok" ? shop : { kits: [] }], drawKits);
    draw("loja", [shop, { category, sought }], drawShop);
  }
  draw("achados", [packages || {}], drawPackages);
  if (crew) { draw("agentes", [crew], drawCrew); draw("modelos", [crew], drawTemplates); }
  if (keyring) { draw("contas", [keyring], drawAccounts); draw("entrar", [keyring], drawProviders); }
  if (keyring && crew) draw("programas", [crew, keyring], drawTools);
  if (bots) { draw("telegram", [bots], drawControl); draw("bots", [bots], drawBots); }
  if (works) { draw("projetos", [works], drawProjects); draw("baixados", [works.status === "ok" ? { status: "ok", items: works.clones } : works], (now) => drawClones(now.items)); }
  draw("achados-git", [gits || {}], drawGits);
  if (measures) draw("dia", [measures], drawDay);
  paintFiles();
}

async function fetched(path, keep) {
  try { keep({ status: "ok", ...(await ask(path)) }); } catch (error) { keep({ status: "error", detail: error.message }); }
}

const READS = {
  inicio: () => [fetched("/api/history", (found) => { measures = found; })],
  loja: () => [fetched("/api/store", (found) => { shop = found; if (found.ready && (!packages || !packages.page)) readPackages(); })],
  contas: () => [fetched("/api/accounts", (found) => { keyring = found; }), fetched("/api/agents", (found) => { crew = found; })],
  agentes: () => [fetched("/api/agents", (found) => { crew = found; })],
  bots: () => [fetched("/api/bots", (found) => { bots = found; })],
  projetos: () => [fetched("/api/projects", (found) => { works = found; })],
  arquivos: () => [fetched("/api/files", (found) => { shelves = found; })],
};

/** Só busca o que a seção aberta mostra. */
async function loadHub() {
  const name = viewName();
  if (!READS[name] || !latest) return;
  await Promise.all(READS[name]());
  paintHub();
  if (name === "arquivos" && shelves.status === "ok") {
    if (!where.shelf) where.shelf = shelves.shelves[0]?.id || "";
    await loadFolder();
  }
  if (name === "loja" && shop.ready && !updates) {
    updates = {};
    try { updates = await ask("/api/store/updates"); } catch (error) { updates = { error: error.message }; }
    paintHub();
  }
}

function paint() {
  const { health, node, tasks, mesh, server } = latest;
  const named = { names: Object.fromEntries((mesh.peers || []).map((peer) => [peer.id, peer.name])) };
  const machine = server.status === "ok" ? server : { disk_total_mb: null, load_percent: null };
  const phone = latest.phone.status === "ok" ? latest.phone : { checks: [] };
  const measured = node.status === "ok" ? node : {};
  const helpers = latest.hub.helpers || [];
  $("t-inicio").textContent = serverTitle(server);
  $("aparelho").textContent = [phone.name, phone.android ? `Android ${phone.android}` : null, phone.chip].filter(Boolean).join(" · ");
  draw("servidor", [server], drawServer);
  draw("consumo", [node, machine], drawUse);
  draw("mapa", [swarm()], drawMap);
  draw("noar", [server], drawAfloat);
  draw("servicos", [server], drawServices);
  draw("garantias", [server, phone], drawGuarantees);
  draw("guarda", [server], drawGuard);
  draw("acontecimentos", [server], (now) => drawEvents(now, true));
  draw("diario", [server], (now) => drawEvents(now, false));
  draw("resumo", [health], drawSummary);
  draw("recentes", [tasks, named], drawRecent);
  draw("tarefas", [tasks, named, { state: filter }], drawTasks);
  draw("saida", [latest.outbox, named], drawOutbox);
  draw("frota", [mesh, measured, helpers], drawFleet);
  draw("pares", [mesh, helpers], drawPeers);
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
  draw("app", [], drawApp);
  paintLog();
  const falling = (server.services || []).filter((item) => item.state === "FAILING").length;
  badge("n-servicos", falling, "bad", plural(falling, "serviço caindo", "serviços caindo"));
  const waiting = (mesh.waiting || []).length;
  badge("n-mesh", waiting, "warn", plural(waiting, "decisão esperando você", "decisões esperando você"));
  const wrong = (health.checks || []).filter((check) => check.status !== "ok");
  badge("n-sistema", wrong.length, wrong.some((check) => check.status === "fail") ? "bad" : "warn", plural(wrong.length, "aviso", "avisos"));
}

const viewName = () => { const name = location.hash.slice(1); return OLD[name] || (VIEWS.includes(name) ? name : "inicio"); };

/** A página fica no endereço: recarregar e o botão de voltar funcionam. */
function route() {
  const name = viewName();
  for (const view of VIEWS) $(`v-${view}`).hidden = view !== name;
  const group = Object.keys(GROUPS).find((id) => GROUPS[id].includes(name)) || "inicio";
  for (const bar of document.querySelectorAll(".parts")) bar.hidden = bar.id !== `p-${group}`;
  for (const link of document.querySelectorAll(".tabs a, .parts a")) {
    if (link.dataset.group === group || link.hash === `#${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.querySelector(".parts:not([hidden]) [aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" });
  window.scrollTo(0, 0);
  if ($("ficha").open) $("ficha").close();
  if (name === "processos") paintPulse();
  if (latest && name === "registro") paintLog();
  loadHub();
}

// ---- partida ------------------------------------------------------------------------------------

$("atualizar").addEventListener("click", () => { updates = null; refresh(true); });
$("voltar").addEventListener("click", () => $("confirma").close());
$("confirmar").addEventListener("click", confirmPending);
$("confirma").addEventListener("close", () => { pending = null; });
$("buscar").addEventListener("click", openSearch);
$("comandos").addEventListener("click", openSearch);
$("termo").addEventListener("input", paintSearch);
$("busca").addEventListener("keydown", searchKeys);
$("busca").addEventListener("click", (event) => { if (event.target === $("busca")) $("busca").close(); });
$("achar").addEventListener("input", () => { needle = $("achar").value.trim(); if (latest) paintLog(); });
document.addEventListener("keydown", (event) => {
  const quick = event.key === "k" && (event.ctrlKey || event.metaKey);
  if (!quick && (event.key !== "/" || event.ctrlKey || event.altKey || event.metaKey || event.target.closest("input, textarea, select"))) return;
  if (document.querySelector("dialog[open]")) return;
  event.preventDefault();
  openSearch();
});
$("achar-app").addEventListener("input", searchShop);
$("achar-git").addEventListener("submit", searchGit);
window.addEventListener("beforeinstallprompt", (event) => { event.preventDefault(); installer = event; $("instalar").hidden = false; });
window.addEventListener("appinstalled", () => { installer = null; $("instalar").hidden = true; });
$("instalar").addEventListener("click", () => { installer?.prompt(); installer = null; $("instalar").hidden = true; });
$("achar-acao").addEventListener("input", () => { wanted = $("achar-acao").value; paintActions(); });
$("corpo-acao").addEventListener("submit", submitAction);
$("parar").addEventListener("click", stopJob);
$("fechar").addEventListener("click", () => $("acao").close());
$("fechar-ficha").addEventListener("click", () => $("ficha").close());
$("ficha").addEventListener("close", () => $("corpo-ficha").replaceChildren()); // chave digitada não fica na página
$("novo-bot").addEventListener("click", () => connectBot(""));
$("rodando").addEventListener("click", () => { const busy = jobs.find((job) => job.state === "RUNNING"); if (busy) openJob(busy); });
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
$("enviar-arquivo").addEventListener("change", () => { const list = [...$("enviar-arquivo").files]; $("enviar-arquivo").value = ""; sendFiles(list); });
$("nova-pasta").addEventListener("click", () => sheet("Nova pasta", form([{ name: "name", label: "Nome", hint: "fotos" }], "Criar", async ({ name }) => { await change("/api/files/make", { path: inside(name) }, "Pasta criada."); $("ficha").close(); })));
$("novo-texto").addEventListener("click", () => editText(""));
for (const kind of ["dragover", "dragleave", "drop"]) {
  $("solta").addEventListener(kind, (event) => {
    event.preventDefault();
    $("solta").classList.toggle("over", kind === "dragover");
    if (kind === "drop") sendFiles([...event.dataTransfer.files]);
  });
}
for (const button of document.querySelectorAll("[data-do]")) button.addEventListener("click", () => (button.dataset.do === "agents.create" ? studio(null) : openAction(button.dataset.do)));
window.addEventListener("hashchange", route);
const idle = () => { if (!document.hidden && !document.querySelector("dialog[open]")) refresh(); };
document.addEventListener("visibilitychange", () => { idle(); if (!document.hidden) beat(); });
setInterval(idle, REFRESH_MS);
setInterval(() => { if (!document.hidden) beat(); }, PULSE_MS);
route();
paintBackground();
beat();
refresh().then(() => { loadActions(); loadJobs(); watchTalk(); });
