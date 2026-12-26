import { ask, ChatError } from "./api.js?v=sse";
import { progressText, questionLanguage } from "./progress.js";
import { closeInsights, documentCount, duration, element, route, selectAnswer } from "./citations.js";

const main = document.querySelector("main");
const log = document.querySelector("#log");
const form = document.querySelector("form");
const input = document.querySelector("textarea");
const send = document.querySelector("#send");
const title = document.querySelector(".toolbar h1");
let conversationId;
let pending;
let lastLanguage = "en";

function inline(parent, text, data) {
  for (const piece of text.split(/(\[\d+\]|\*\*[^*]+\*\*)/g)) {
    const id = Number(piece.slice(1, -1));
    if (piece.startsWith("**")) {
      parent.append(element("strong", piece.slice(2, -2)));
    } else if (piece.startsWith("[") && data.citations.some(item => item.id === id)) {
      const button = element("button", id, "cite");
      button.setAttribute("aria-label", "Show source " + id);
      button.onclick = () => selectAnswer(button.closest("article"), data, "sources", id);
      parent.append(button);
    } else {
      parent.append(piece);
    }
  }
}

function renderAnswer(container, data) {
  const lines = data.answer.split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    if (line.includes("|") && /^\|?\s*:?-{3,}:?\s*\|/.test(lines[i + 1]?.trim())) {
      const wrapper = element("div", null, "scroll");
      wrapper.tabIndex = 0;
      wrapper.setAttribute("role", "region");
      wrapper.setAttribute("aria-label", "Answer table");
      const table = element("table");
      const start = i;
      while (lines[i]?.includes("|")) {
        if (i !== start + 1) {
          const row = table.insertRow();
          for (const value of lines[i].trim().replace(/^\||\|$/g, "").split("|")) {
            const cell = element(i === start ? "th" : "td");
            inline(cell, value.trim(), data);
            row.append(cell);
          }
        }
        i++;
      }
      i--;
      wrapper.append(table);
      container.append(wrapper);
    } else if (/^[-*]\s/.test(line)) {
      if (container.lastElementChild?.tagName !== "UL") container.append(element("ul"));
      const item = element("li");
      inline(item, line.slice(2), data);
      container.lastElementChild.append(item);
    } else {
      const paragraph = element(/^#{1,6}\s/.test(line) ? "strong" : "p");
      inline(paragraph, line.replace(/^#{1,6}\s/, ""), data);
      container.append(paragraph);
    }
  }
}

function appendAnswer(data) {
  const article = element("article");
  article.id = "answer-" + data.answer_id;
  const heading = element("h3", "ABB Atlas");
  const icon = element("img");
  icon.src = "/ui/assets/logo.svg";
  icon.alt = "";
  heading.prepend(icon);
  const answer = element("div", null, "answer");
  renderAnswer(answer, data);
  const meta = element("div", null, "meta");
  const count = documentCount(data.citations);
  const refs = element("button", count + (count === 1 ? " source" : " sources"));
  refs.onclick = () => selectAnswer(article, data, "sources");
  const details = element("button", "View response details ›");
  details.onclick = () => selectAnswer(article, data, "details");
  const copy = element("button", null, "copy");
  copy.setAttribute("aria-label", "Copy answer");
  copy.title = "Copy answer";
  const copyIcon = document.querySelector("#copy-icon").content.firstElementChild.cloneNode(true);
  copy.append(copyIcon);
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(data.answer);
      copy.textContent = "✓";
    } catch {
      copy.textContent = "Copy failed";
    }
    setTimeout(() => { copy.replaceChildren(copyIcon); }, 1600);
  };
  meta.append(element("span", route(data), "badge"), element("span", duration(data.total_ms)));
  if (count) meta.append(refs);
  meta.append(details, copy);
  article.append(heading, answer, meta);
  log.append(article);
  selectAnswer(article, data);
  log.scrollTop = Math.min(article.offsetTop - log.offsetTop, log.scrollHeight - log.clientHeight);
}

function updateInput() {
  input.style.height = "auto";
  input.style.height = input.scrollHeight + "px";
  send.disabled = Boolean(pending) || !input.value.trim();
  document.querySelector("#count").textContent = input.value.length > 1750 ? input.value.length + " / 2000" : "";
}

async function submit(event) {
  event.preventDefault();
  const question = input.value.trim();
  if (pending || !question) return;
  const language = questionLanguage(question, lastLanguage);
  lastLanguage = language;
  pending = new AbortController();
  const { signal } = pending;
  if (main.classList.contains("empty")) {
    main.classList.remove("empty");
    title.textContent = question;
    title.title = question;
    input.placeholder = "Ask a follow-up question…";
    document.querySelector(".tabs button").click();
    document.querySelector("#sources").replaceChildren(element("p", progressText(language, "received")));
    document.querySelector("#details").replaceChildren();
  }
  const message = element("div", question, "user");
  message.append(element("time", new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })));
  const waiting = element("div", null, "waiting");
  waiting.lang = language;
  const progress = element("p", progressText(language, "received"));
  progress.setAttribute("role", "status");
  const dots = element("span", null, "waiting-dots");
  dots.setAttribute("aria-hidden", "true");
  dots.append(element("i"), element("i"), element("i"));
  waiting.append(progress, dots);
  log.append(message, waiting);
  log.scrollTop = log.scrollHeight;
  input.value = "";
  updateInput();
  input.focus();
  try {
    const data = await ask(question, conversationId, signal, language, stage => {
      const text = progressText(language, stage);
      if (text && progress.textContent !== text) progress.textContent = text;
    });
    if (signal.aborted) return;
    conversationId = data.conversation_id;
    waiting.remove();
    appendAnswer(data);
  } catch (error) {
    if (signal.aborted) return;
    waiting.className = "failure";
    const edit = element("button", progressText(language, "edit"));
    edit.onclick = () => {
      if (!input.value) input.value = question;
      updateInput();
      input.focus();
    };
    const message = error instanceof ChatError ? error.message : progressText(language, "unavailable");
    waiting.setAttribute("role", "alert");
    waiting.replaceChildren(message + " ", edit);
    log.scrollTop = log.scrollHeight;
    if (!conversationId) document.querySelector("#sources").textContent = progressText(language, "unavailable");
  } finally {
    if (!signal.aborted) {
      pending = null;
      updateInput();
    }
  }
}

export function initChat() {
  form.onsubmit = submit;
  input.oninput = updateInput;
  input.onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!send.disabled) form.requestSubmit();
    }
  };
  document.querySelector("#reset").onclick = () => {
    pending?.abort();
    pending = null;
    conversationId = undefined;
    lastLanguage = "en";
    closeInsights();
    log.replaceChildren();
    main.classList.add("empty");
    input.value = "";
    input.placeholder = "Ask a question about ABB…";
    updateInput();
    input.focus();
  };
}
