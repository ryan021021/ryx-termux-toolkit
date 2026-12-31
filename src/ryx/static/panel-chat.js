"use strict";
// A conversa com a IA.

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
