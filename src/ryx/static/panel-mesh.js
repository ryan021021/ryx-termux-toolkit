"use strict";
// A rede de aparelhos: quem está nela, o que cada um pode, e entrar por código ou QR.
// Roda depois do panel.js e antes do panel-hub.js, que guarda o estado e dá a partida.

function openJoin() {
  sheet("Juntar outro celular", el("p", { class: "say", text: "Os dois no mesmo Wi-Fi, com o Kraken aberto." }),
    el("ol", { class: "steps" },
      step(false, "Um mostra o código", "Vale uma vez e por cinco minutos.", el("div", { class: "orders" }, press("Mostrar o código aqui", showCode, "main"))),
      step(false, "O outro digita", "Ele abre Rede, Juntar outro celular, e escolhe digitar.", el("div", { class: "orders" }, press("Digitar um código aqui", typeCode)))),
    note("Quem entra não pode fazer nada até você dar permissão. Para um chegar no outro, o acesso por SSH fica ligado neste celular, só com chave e sem senha."));
}

async function showCode() {
  try { waitJoin(await ask("/api/mesh/invite", {})); } catch (error) { notice(error.message, true); }
}

function typeCode() {
  sheet("Digitar o código", note("São 24 letras e números. Maiúscula, traço e espaço não importam."),
    form([{ name: "code", label: "Código que está na tela do outro", hint: "XXXX-XXXX-XXXX-XXXX-XXXX-XXXX" }], "Entrar na rede", async (given) => waitJoin(await ask("/api/mesh/enter", given))));
}

/** A câmera só abre aqui, e fecha com a ficha. Quem lê a imagem é o próprio navegador. */
async function scanComputer() {
  const film = el("video", { class: "lens", muted: true, playsinline: true, "aria-label": "Câmera" });
  const said = note("Aponte para o QR code que está na tela do computador.");
  const send = async (given) => waitJoin(await ask("/api/mesh/scan", given));
  sheet("Conectar um computador", el("p", { class: "say", text: "No computador, abra o Kraken. Os dois na mesma rede." }), film, said,
    form([{ name: "code", label: "Sem câmera? Digite o código que está embaixo do QR", hint: "XXXX-XXXX-XXXX-XXXX-XXXX-XXXX" }], "Conectar", send));
  const give = (text) => { film.remove(); said.textContent = text; };
  if (!("BarcodeDetector" in window) || !navigator.mediaDevices) { give("Este navegador não lê QR code. Digite o código."); return; }
  let stream = null;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
    film.srcObject = stream;
    await film.play();
    const reader = new BarcodeDetector({ formats: ["qr_code"] });
    while (film.isConnected && $("ficha").open) {
      const seen = (await reader.detect(film)).map((item) => item.rawValue).find((text) => text.startsWith("KRAKEN:"));
      if (seen) { give("Li o código. Procurando o computador."); await send({ code: seen }); break; }
      await new Promise((done) => setTimeout(done, 200));
    }
  } catch (error) {
    if (film.isConnected) give(error.name === "NotAllowedError" ? "A câmera não foi liberada. Digite o código." : stream ? error.message : "Não consegui abrir a câmera. Digite o código.");
    else notice(error.message, true);
  } finally {
    stream?.getTracks().forEach((track) => track.stop());
  }
}

async function answerJoin(answer) {
  try { waitJoin(await ask("/api/mesh/answer", { answer })); } catch (error) { notice(error.message, true); }
}

const remaining = el("p", { class: "quiet" });
const JOIN = {
  WAITING: (now) => now.seeking ? ["Procurando o computador", el("p", { class: "say", text: "Ele chama este celular em alguns segundos." }), remaining, note("Deixe a janela do Kraken aberta no computador, com o mesmo código na tela."), now.detail ? el("p", { class: "why bad", role: "alert", text: now.detail }) : null] : ["Digite no outro celular", el("p", { class: "code" }, el("span", { text: now.code.slice(0, 15) }), el("span", { text: now.code.slice(15) })), remaining, note("No outro: Kraken, Rede, Juntar outro celular, Digitar um código."), now.detail ? el("p", { class: "why bad", role: "alert", text: now.detail }) : null],
  ASKED: (now) => [`${now.name} quer entrar`, el("p", { class: "say", text: now.from ? "É o celular que está na sua mão?" : "É o computador que está na sua frente?" }), note(now.from ? `Endereço ${now.from}.` : "Com o painel, ele manda neste servidor inteiro. Dá para tirar aqui a qualquer hora."), now.returning ? el("p", { class: "why bad", text: "Você já tirou este aparelho da rede antes." }) : null,
    el("div", { class: "orders" }, now.from ? null : press("Sim, e abrir o painel nele", () => answerJoin("panel"), "main"), press(now.from ? "Sim, pode entrar" : "Só entrar", () => answerJoin("yes"), now.from ? "main" : ""), press("Não", () => answerJoin("no")))],
  JOINING: (now) => ["Juntando", el("p", { class: "say", text: now.name ? `Testando a conexão com ${now.name}.` : "Agora aceite este celular na tela do outro." }), note("Pode levar um minuto.")],
};

let joining = 0;

/** Uma espera por vez. Fechar a ficha com o código na tela fecha o convite. */
async function waitJoin(first) {
  const turn = ++joining;
  let now = first, shown = "";
  while (turn === joining && JOIN[now.state]) {
    const look = [now.state, now.name, now.code, now.detail].join("|");
    if (look !== shown) { sheet(...JOIN[now.state](now)); shown = look; }
    if (known(now.seconds)) remaining.textContent = `Vale por mais ${span(now.seconds)}.`;
    await new Promise((done) => setTimeout(done, 1500));
    if (turn !== joining) return;
    if (!$("ficha").open && now.state !== "JOINING") {
      joining += 1;
      try { await ask("/api/mesh/answer", { answer: now.state === "ASKED" ? "no" : "close" }); } catch { /* já tinha fechado */ }
      return;
    }
    try { now = await ask("/api/mesh/join"); } catch (error) { notice(error.message, true); return; }
  }
  if (turn !== joining) return;
  if ($("ficha").open) $("ficha").close();
  const good = now.state === "JOINED";
  notice(good ? `${now.name} entrou na rede.${now.detail ? ` Atenção: ${now.detail}` : " A conexão funcionou."}` : now.state === "DENIED" ? "Recusado. Nada mudou." : now.detail || "O convite fechou. Nada mudou.", !good || Boolean(now.detail));
  refresh();
  loadActions();
}

function drawFleet(mesh, node, helpers) {
  const active = mesh.peers.filter((peer) => peer.state === "AUTHORIZED");
  const total = helpers.reduce((sum, item) => sum + (item.models?.length || 0), 0);
  return [visiting ? note("Você está neste celular pelo computador. Quem entra na rede e o que cada um pode, só na tela dele.") : null, el("p", { class: "say", text: active.length ? `${plural(active.length + 1, "aparelho", "aparelhos")} trabalhando juntos.` : "Só este aparelho, por enquanto." }),
    el("div", { class: "orders" }, visiting ? null : press("Conectar um computador", scanComputer, "main"), visiting ? null : press("Juntar outro celular", openJoin), active.length ? doing("node.fleet", "Ver o que cada um tem no ar") : null),
    mesh.node_id ? tiles([["Identidade", mesh.node_id], ["Memória daqui", known(node.mem_total_mb) ? size(node.mem_total_mb) : null, "cada um usa a sua"], ["Espaço livre", known(node.disk_free_mb) ? size(node.disk_free_mb) : null], ["Emprestando IA", number(helpers.length), total ? plural(total, "modelo", "modelos") : "nenhum outro aparelho"]]) : null,
    mesh.node_id && !visiting ? el("details", { "data-key": "juntar" }, el("summary", { id: "h-juntar", text: "Sem o mesmo Wi-Fi, ou pelo terminal" }), el("ol", { class: "steps" },
      step(false, "Mostre o cartão aqui", "Um código para copiar, com uma conferência de 16 letras.", doing("node.card", "Mostrar o cartão deste")),
      step(false, "Leia no outro", "No Termux dele, com o código e a conferência que você vê nesta tela:", copyable("ryx node join CARTÃO --check CONFERÊNCIA --apply --yes")),
      step(false, "Faça o caminho de volta", "Mostre o cartão dele e leia aqui."))) : null];
}

const GRANT = { painel: "abrir o painel daqui e mandar em tudo", servicos: "comandar serviços daqui", responder: "responder perguntas daqui com a IA dele", apresentar: "trazer os computadores dele, já com o painel aberto" };

function drawPeers(mesh, helpers) {
  const line = (name, value) => [el("dt", { text: name }), el("dd", {}, value)];
  const cards = mesh.peers.map((peer) => {
    const active = peer.state === "AUTHORIZED";
    const help = helpers.find((item) => item.peer === peer.id);
    const has = Object.fromEntries(Object.keys(GRANT).map((kind) => [kind, peer.powers.includes(kind)]));
    const rest = peer.grants.filter((name) => !GRANT[name]);
    const toggle = (kind) => el("li", {}, el("span", { text: `Pode ${GRANT[kind]}` }),
      el("button", { type: "button", role: "switch", "aria-checked": String(has[kind]), "aria-label": `Pode ${GRANT[kind]}`, text: has[kind] ? "Sim" : "Não", on: () => openAction(has[kind] ? "node.deny" : "node.grant", { peer: peer.id, kind }, true) }));
    return el("li", {}, el("p", { class: "what", text: peer.name }),
      active ? status(PRESENCE[peer.presence] || ["unknown", "?", "presença desconhecida"]) : status(["off", "–", "Fora da rede, sem acesso"]),
      active ? (peer.enters ? visiting ? null : el("ul", { class: "powers" }, Object.keys(GRANT).map(toggle)) : note("Este celular chama ele; ele não entra aqui.")) : null,
      active ? el("dl", {}, rest.length ? line("Também pode", rest.map((name) => `rodar ${name}`).join(", ")) : null, help ? line("Empresta", help.models.join(", ") || "IA") : null,
        peer.via ? line("Veio por", mesh.peers.find((item) => item.id === peer.via)?.name || peer.via) : null, line("Endereço", peer.address || "só chama"), line("Respondeu", known(peer.seen_seconds_ago) ? `há ${span(peer.seen_seconds_ago)}` : "nunca"), line("Id", el("code", { text: peer.id }))) : null,
      active ? el("div", { class: "orders" }, peer.address ? doing("node.service", "Comandar serviço", { peer: peer.id }) : null, peer.address ? doing("node.diag", "Testar conexão", { peer: peer.id }) : null, peer.enters && !visiting ? doing("node.grant", "Outra permissão", { peer: peer.id }) : null, visiting ? null : doing("node.revoke", "Tirar da rede", { peer: peer.id }, "plain")) : null);
  });
  return [drawWaiting(mesh.waiting), cards.length ? el("ul", { class: "peers" }, cards) : empty("Nenhum outro aparelho ainda.")];
}
