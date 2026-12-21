"use strict";
const TEXT = {
  en: {
    local: "Use local model", send: "Send", ask: "Ask about your tax figures, for example: What was my salary in 2022?",
    stays: "Nothing leaves this machine.",
    leaves: "The question and the figures, with identifiers masked, go to the public model.",
    thinking: "Working…", facts: "Verified facts", sources: "Sources", receipt: "Redaction Receipt",
    failed: "That did not work", note: "Not tax advice.",
  },
  es: {
    local: "Usar modelo local", send: "Enviar",
    ask: "Pregunta por tus cifras, por ejemplo: ¿Cuál fue mi sueldo en 2022?",
    stays: "Nada sale de este equipo.",
    leaves: "La pregunta y las cifras, con los identificadores ocultos, se envían al modelo público.",
    thinking: "Pensando…", facts: "Datos verificados", sources: "Fuentes", receipt: "Recibo de anonimización",
    failed: "No ha funcionado", note: "No es asesoramiento fiscal.",
  },
}[document.documentElement.lang];

const byId = (id) => document.getElementById(id);
const log = byId("log"), form = byId("form"), question = byId("question"), local = byId("local"), send = byId("send");
const session = crypto.randomUUID();

// text only: what the model and the filings say is never read as HTML
function add(parent, tag, text, cls) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text) node.textContent = text;
  parent.appendChild(node);
  return node;
}

function fold(parent, title, body, open) {
  const box = add(parent, "details");
  box.open = open;
  add(box, "summary", title);
  add(box, "pre", body);
}

function show(answer, event) {
  if (event.type === "receipt") fold(answer, TEXT.receipt, event.text, true);
  if (event.type === "error") add(answer, "p", `${TEXT.failed}: ${event.text}`, "warning");
  if (event.type !== "answer") return;
  if (event.warning) add(answer, "p", event.warning, "warning");
  if (event.text) add(answer, "p", event.text, "text");
  fold(answer, TEXT.facts, event.facts, !event.text);
  fold(answer, TEXT.sources, event.sources, false);
}

async function ask(text) {
  const turn = add(log, "div", "", "turn");
  add(turn, "div", text, "question");
  const answer = add(turn, "div", "", "answer");
  const waiting = add(answer, "p", TEXT.thinking, "hint");
  send.disabled = true;
  try {
    const response = await fetch("/api/ask", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: text, local: local.checked, session }),
    });
    if (!response.ok) throw new Error((await response.json()).error);
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (pending + value).split("\n");
      pending = lines.pop();
      for (const line of lines) {
        show(answer, JSON.parse(line));
        answer.appendChild(waiting);
      }
    }
  } catch (error) {
    add(answer, "p", `${TEXT.failed}: ${error.message}`, "warning");
  }
  waiting.remove();
  send.disabled = false;
  turn.scrollIntoView({ block: "end" });
}

const where = () => { byId("where").textContent = `${local.checked ? TEXT.stays : TEXT.leaves} ${TEXT.note}`; };
for (const node of document.querySelectorAll("[data-text]")) node.textContent = TEXT[node.dataset.text];
question.placeholder = TEXT.ask;
local.addEventListener("change", where);
where();

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = question.value.trim();
  if (!text || send.disabled) return;
  question.value = "";
  ask(text);
});
question.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});
