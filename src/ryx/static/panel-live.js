"use strict";
// O que muda sozinho: medidas, processos, serviços, tarefas e backups.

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

// ---- backups ------------------------------------------------------------------------------------

function drawBackups(backups) {
  if (!backups.items.length) return [el("div", { class: "empty" }, el("p", { class: "quiet", text: "Nenhum backup ainda." }), doing("backup.create", "Fazer o primeiro"))];
  return [el("ul", { class: "rows" }, backups.items.map((item, at) => el("li", {}, el("div", { class: "row two" },
    el("div", { class: "body" }, el("p", { class: "what", text: item.name }), el("p", { class: "meta" }, when(item.at), ` · ${number(Math.max(1, item.bytes / 1024))} KB${at >= backups.keep ? " · sai na próxima limpeza" : ""}`)),
    doing("backup.verify", "Conferir", { archive: item.name }))))),
  el("p", { class: "meta", text: `A limpeza deixa os ${number(backups.keep)} mais novos. Restaurar é no terminal, porque pode escrever por cima de arquivos:` }), copyable("ryx backup restore --help")];
}
