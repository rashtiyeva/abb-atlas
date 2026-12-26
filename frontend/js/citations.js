const panel = document.querySelector("aside");
const sources = document.querySelector("#sources");
const details = document.querySelector("#details");
const tabs = panel.querySelectorAll(".tabs button");
const mobile = matchMedia("(max-width: 900px)");
let previousFocus;

export function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function duration(ms) {
  return (ms / 1000).toFixed(2) + " s";
}

export function route(data) {
  return { rag: "RAG", web: "Web Search", hybrid: "Hybrid" }[data.answer_source]
    ?? { out_of_scope: "Outside ABB", insufficient_evidence: "Insufficient evidence",
         needs_clarification: "Clarification" }[data.status];
}

export function documentCount(citations) {
  return new Set(citations.map(item => item.source_type + ":" + item.url.split("#")[0])).size;
}

function sourceCard(item) {
  if (!URL.canParse(item.url)) return;
  const url = new URL(item.url);
  if (!["https:", "http:"].includes(url.protocol)) return;
  if (item.page_number) url.hash = "page=" + item.page_number;
  const link = element("a", null, "source");
  link.href = url.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.dataset.id = item.id;
  const label = item.source_type === "web" ? "Live web search"
    : item.page_number ? "PDF · Page " + item.page_number : "Indexed ABB page";
  link.append(element("b", item.id), element("strong", item.title || url.hostname),
    element("span", "↗"), element("span", label, "badge"),
    element("small", url.hostname + url.pathname + url.hash));
  if (item.captured_at) link.append(element("small", "Archived " + item.captured_at.slice(0, 10)));
  sources.append(link);
}

function stat(label, value) {
  const row = element("div", null, "stat");
  row.append(element("span", label), element("strong", value));
  return row;
}

function responseDetails(data) {
  const card = element("section", null, "card");
  card.append(element("h3", "Response details"), stat("Source route", route(data)),
    stat("Response time", duration(data.total_ms)), stat("Sources used", documentCount(data.citations)));
  const timing = element("details");
  timing.append(element("summary", "View pipeline timing"));
  const stages = [
    ["Query preparation", data.query_preparation_ms],
    ["Retrieval", data.retrieval_ms],
    ["Reranking", data.reranking_ms],
    ["Web search", data.web_search_status ? data.web_search_ms : null],
    ["LLM generation", data.generation_ms],
  ];
  for (const [label, ms] of stages) {
    if (ms == null) continue;
    const bar = element("div", null, "bar");
    bar.style.width = Math.min(100, 100 * ms / Math.max(data.total_ms, 1)) + "%";
    timing.append(stat(label, ms.toLocaleString("en-US") + " ms"), bar);
  }
  if (data.web_search_status) timing.append(stat("Web search", data.web_search_status.replaceAll("_", " ")));
  card.append(timing);
  details.replaceChildren(card);
}

function showTab(name) {
  for (const tab of tabs) {
    const selected = tab.getAttribute("aria-controls") === name;
    tab.setAttribute("aria-pressed", String(selected));
    document.getElementById(tab.getAttribute("aria-controls")).hidden = !selected;
  }
  panel.scrollTop = 0;
}

export function selectAnswer(article, data, tab, citationId) {
  if (!tab && panel.classList.contains("open")) return;
  document.querySelector(".selected")?.classList.remove("selected");
  article.classList.add("selected");
  panel.dataset.answer = data.answer_id;
  sources.replaceChildren();
  [...data.citations].sort((a, b) => a.id - b.id).forEach(sourceCard);
  if (!sources.childElementCount) sources.append(element("p", "No sources cited for this answer."));
  responseDetails(data);
  showTab(tab || (data.citations.length ? "sources" : "details"));
  if (mobile.matches && tab) {
    previousFocus = document.activeElement;
    panel.classList.add("open");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    document.querySelector(".workspace").inert = true;
    document.querySelector("header").inert = true;
    document.querySelector("#close").focus();
  }
  if (citationId) {
    const card = sources.querySelector('[data-id="' + citationId + '"]');
    card?.classList.add("active");
    card?.scrollIntoView({ block: "nearest" });
  }
}

export function closeInsights() {
  panel.classList.remove("open");
  panel.removeAttribute("role");
  panel.removeAttribute("aria-modal");
  document.querySelector(".workspace").inert = false;
  document.querySelector("header").inert = false;
  previousFocus?.focus();
  previousFocus = null;
}

export function initInsights() {
  for (const tab of tabs) tab.onclick = () => showTab(tab.getAttribute("aria-controls"));
  document.querySelector("#close").onclick = closeInsights;
  mobile.onchange = closeInsights;
  document.addEventListener("keydown", event => {
    if (!panel.classList.contains("open")) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeInsights();
    } else if (event.key === "Tab") {
      const controls = [...panel.querySelectorAll("button, a[href], summary")]
        .filter(control => control.getClientRects().length);
      const first = controls[0];
      const last = controls.at(-1);
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });
}
