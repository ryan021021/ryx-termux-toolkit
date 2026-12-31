"use strict";
// Git, projetos e arquivos.

// ---- git ----------------------------------------------------------------------------------------

/** Endereço colado vai direto ao pedido de baixar; texto pergunta ao GitHub, só quando a pessoa manda. */
async function searchGit(event) {
  event.preventDefault();
  const asked = $("texto-git").value.trim();
  if (/^https:/i.test(asked)) { openAction("projects.get", { repo: asked }); return; }
  if (asked.length < 2) { notice("Escreva o que procura, ou cole um endereço https.", true); return; }
  gits = { asked };
  paintHub();
  let found;
  try { found = await ask(`/api/projects/search?text=${encodeURIComponent(asked)}`); } catch (error) { found = { error: error.message }; }
  if (gits.asked === asked) { gits = { asked, ...found }; paintHub(); }
}

function drawGits(now) {
  if (!now.asked) return [];
  if (now.error) return [el("section", {}, el("p", { class: "quiet", text: now.error }))];
  if (!now.items) return [el("section", {}, el("p", { class: "quiet", text: "Perguntando ao GitHub…" }))];
  if (!now.items.length) return [el("section", {}, el("p", { class: "quiet", text: "Nenhum repositório público com esse texto." }))];
  return [el("section", {}, el("h2", { text: `No GitHub: ${now.asked}` }), el("ul", { class: "crew" }, now.items.map((item) => el("li", {},
    el("div", { class: "title" }, el("h3", { text: item.name }), item.have ? status(["ok", "✓", "Baixado"]) : item.archived ? status(["warn", "!", "Sem manutenção"]) : null),
    item.about ? el("p", { class: "why", text: item.about }) : null,
    note([known(item.stars) ? plural(item.stars, "estrela", "estrelas") : null, item.language, known(item.mb) ? `${number(item.mb)} MB` : null, item.license ? `licença ${item.license}` : "sem licença declarada", item.day ? `mexido em ${item.day.split("-").reverse().join("/")}` : null].filter(Boolean).join(" · ")),
    el("div", { class: "orders" }, item.have ? null : doing("projects.get", "Baixar", { repo: item.url }, "main"), out(item.url, "Ver no GitHub", "plain"))))),
    el("p", { class: "quiet", text: "São programas de outras pessoas: olhe quem fez antes de pôr no ar." }))];
}

function drawClones(items) {
  if (!items.length) return [el("p", { class: "quiet", text: "Nada baixado ainda. Busque acima, ou cole o endereço de um repositório." })];
  return [el("ul", { class: "crew" }, items.map((item) => el("li", {},
    el("div", { class: "title" }, el("h3", { text: item.name }), item.project ? status(["ok", "●", "Publicado"]) : item.kind ? status(["info", "·", item.kind]) : null),
    item.source ? note(`De ${item.source}`) : null, item.at ? el("p", { class: "meta" }, "baixado ou conferido ", when(item.at)) : null,
    item.kind ? null : note("Não reconheci um programa para pôr no ar. Dá para ver os arquivos e usar pelo Termux."),
    el("div", { class: "orders" }, item.kind && !item.project ? doing("projects.serve", "Pôr no ar", { clone: item.name }, "main") : null,
      press("Ver arquivos", () => { where = { shelf: "git", path: item.name }; location.hash = "arquivos"; }, item.kind && !item.project ? null : "main"),
      doing("projects.pull", "Buscar mudanças", { clone: item.name }), doing("projects.drop", "Apagar", { clone: item.name }, "plain")))))];
}

// ---- projetos -----------------------------------------------------------------------------------

function drawProjects(list) {
  const cards = list.items.map((item) => el("li", {},
    el("div", { class: "title" }, el("h3", { text: item.name }), status(SERVICE[item.state] || ["off", "–", "Sem serviço"])),
    el("p", { class: "meta" }, `${item.kind || "sem versão"} · porta ${item.port} · ${plural(item.versions, "versão guardada", "versões guardadas")}`, item.at ? [" · publicado ", when(item.at)] : null),
    note(`De ${item.source}`), item.variables.length ? note(`Variáveis: ${item.variables.join(", ")}`) : null,
    el("div", { class: "orders" }, item.url && item.state === "RUNNING" ? out(item.url, "Abrir", "main") : null, doing("projects.update", "Atualizar", { project: item.name }),
      item.versions > 1 ? doing("projects.rollback", "Voltar versão", { project: item.name }, "plain") : null, press("Registro", () => openLog(item.service), "plain"), doing("projects.remove", "Tirar do ar", { project: item.name }, "plain"))));
  return [cards.length ? el("ul", { class: "crew" }, cards) : el("p", { class: "say", text: "Nenhum projeto no ar. Baixe um repositório e toque em Pôr no ar." }),
    el("p", { class: "quiet", text: "O ryx acha sozinho se é site, Node ou Python, cria o serviço e guarda a versão anterior. Para publicar uma pasta sua, use o terminal:" }),
    copyable("ryx projects deploy meu-site ~/minha-pasta --apply --yes")];
}

// ---- arquivos -----------------------------------------------------------------------------------

const bytes = (value) => (!known(value) ? "" : value < 1024 ? `${number(value)} B` : value < 1048576 ? `${number(value / 1024)} KB` : size(value / 1048576));
const inside = (name) => (where.path ? `${where.path}/${name}` : name);
const address = (path) => `shelf=${encodeURIComponent(where.shelf)}&path=${encodeURIComponent(path)}`;

function goFolder(shelf, path) {
  where = { shelf, path };
  loadFolder();
}

async function loadFolder() {
  const asked = { ...where };
  let found;
  try { found = { status: "ok", ...(await ask(`/api/files/list?${address(where.path)}`)) }; } catch (error) { found = { status: "error", detail: error.message }; }
  if (asked.shelf !== where.shelf || asked.path !== where.path) return;
  folder = found;
  paintHub();
}

/** Faz, avisa e lê a pasta de novo. */
async function change(path, body, said) {
  await ask(path, { shelf: where.shelf, ...body });
  notice(said);
  await loadHub();
}
const tryChange = (...args) => change(...args).catch((error) => notice(error.message, true));

function drawFiles(list, limits) {
  if (list.status === "none") return [el("p", { class: "quiet", text: "Escolha uma pasta." })];
  const rows = list.items.map((item) => {
    const path = inside(item.name);
    const isFolder = item.kind === "pasta";
    const open = isFolder ? () => goFolder(where.shelf, path) : item.size <= limits.text ? () => editText(path) : null;
    return el("li", {}, icon(isFolder ? "pasta" : "arquivo"),
      open ? el("button", { type: "button", class: "plain name-link", text: item.name, on: open }) : el("span", { class: "what", text: item.name }),
      el("span", { class: "meta" }, `${isFolder ? "pasta" : item.kind === "atalho" ? "atalho" : bytes(item.size)} · `, when(item.at)),
      el("div", { class: "do" }, item.kind === "arquivo" ? el("a", { class: "press plain", href: `/baixar?${address(path)}`, download: item.name, text: "Baixar" }) : null,
        list.writable ? [press("Mover", () => renameFile(path), "plain"), press("Apagar", () => tryChange("/api/files/trash", { path }, `${item.name} foi para a lixeira.`), "plain")] : null));
  });
  return [rows.length ? el("ul", { class: "files" }, rows) : el("p", { class: "quiet", text: "Pasta vazia. Arraste arquivos para cá ou toque em Enviar." }),
    list.more ? note("Pasta grande: mostro só uma parte.") : null, list.writable ? null : note("Esta pasta é só para olhar e baixar.")];
}

function drawTrash(items) {
  if (!items.length) return [el("p", { class: "quiet", text: "Vazia." })];
  return [lines(items.map((item) => el("li", {}, el("span", { class: "what", text: item.path }), el("p", { class: "meta" }, "apagado ", when(item.at)),
    press("Devolver", async () => {
      try { await ask("/api/files/restore", { shelf: item.shelf, id: item.id }); notice(`${item.path} voltou.`); await loadHub(); } catch (error) { notice(error.message, true); }
    }))))];
}

const renameFile = (path) => sheet("Mover ou mudar o nome", form([{ name: "target", label: "Novo caminho nesta estante", value: path }], "Mover", async ({ target }) => {
  await change("/api/files/move", { path, target }, "Movido.");
  $("ficha").close();
}));

async function editText(path) {
  let found = { text: "", base: "" };
  if (path) {
    try { found = await ask(`/api/files/read?${address(path)}`); } catch (error) { notice(error.message, true); return; }
  }
  const area = el("textarea", { class: "editor", rows: 18, spellcheck: "false", "aria-label": "Texto do arquivo", text: found.text });
  if (!folder.writable) { area.readOnly = true; sheet(path, area); return; }
  sheet(path || "Novo texto", form(path ? [] : [{ name: "name", label: "Nome do arquivo", hint: "notas.txt" }], "Salvar", async ({ name }) => {
    const target = path || inside(name);
    await change("/api/files/save", { path: target, text: area.value, base: found.base }, `${target} salvo.`);
    $("ficha").close();
  }, area));
}

/** Um por vez: o celular grava devagar e o servidor recusa muitos envios juntos. */
async function sendFiles(list) {
  if (!folder?.writable) { notice("Abra uma pasta que aceite arquivos.", true); return; }
  for (const file of list) {
    const target = `/api/files/upload?${address(inside(file.name))}`;
    try {
      await new Promise((done, fail) => {
        const request = new XMLHttpRequest();
        request.open("POST", target);
        request.setRequestHeader("Content-Type", "application/octet-stream");
        request.setRequestHeader("X-Ryx-CSRF", csrf);
        request.upload.addEventListener("progress", (event) => notice(`Enviando ${file.name}: ${number((100 * event.loaded) / Math.max(1, event.total))}%`));
        request.addEventListener("error", () => fail(new PanelError(`${file.name}: a conexão caiu no envio.`)));
        request.addEventListener("load", () => {
          if (request.status === 200) { done(); return; }
          let said = "o painel recusou o envio";
          try { said = JSON.parse(request.responseText).error || said; } catch { /* resposta sem JSON: fica o texto de cima */ }
          fail(new PanelError(`${file.name}: ${said}`));
        });
        request.send(file);
      });
    } catch (error) {
      notice(error.message, true);
      await loadHub();
      return;
    }
  }
  notice(list.length === 1 ? `${list[0].name} enviado.` : `${number(list.length)} arquivos enviados.`);
  await loadHub();
}
