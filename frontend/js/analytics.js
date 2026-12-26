const view = document.getElementById("analytics");
const status = document.getElementById("analytics-status");
const retry = document.getElementById("analytics-retry");
const charts = new Map();
const counts = new Intl.NumberFormat("en");
const seconds = new Intl.NumberFormat("en", { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });
const motion = matchMedia("(prefers-reduced-motion: reduce)");
let activeRequest;
let period = "7d";

function metric(id, value) {
  document.getElementById(id).textContent = value;
}

function ratio(count, total) {
  return total ? percent.format(count / total) : "—";
}

function duration(ms) {
  return ms === null ? "—" : seconds.format(ms / 1000) + " s";
}

function dateLabels(data) {
  const formats = {
    hour: { hourCycle: "h23", hour: "2-digit", minute: "2-digit" },
    day: { month: "short", day: "numeric" },
    month: { month: "short", year: "2-digit" },
    year: { year: "numeric" },
  };
  const labels = new Intl.DateTimeFormat("en", { timeZone: "UTC", ...formats[data.bucket] });
  return data.series.map(row => labels.format(new Date(row.start)));
}

function renderChart(canvasId, labels, data, hasData, durationAxis = false) {
  const canvas = document.getElementById(canvasId);
  const panel = canvas.closest(".chart-panel");
  const empty = panel.querySelector(".chart-empty");
  const controls = panel.querySelector(".chart-controls");
  canvas.parentElement.hidden = !hasData || !window.Chart;
  controls.hidden = canvas.parentElement.hidden;
  empty.hidden = !canvas.parentElement.hidden;
  if (!window.Chart && hasData) empty.textContent = "Chart unavailable. You can still open the data table below.";
  if (canvas.parentElement.hidden) return;

  const stacked = !durationAxis;
  let chart = charts.get(canvasId);
  const animation = motion.matches ? false : { duration: 200 };
  if (!chart) {
    chart = new window.Chart(canvas, {
      type: stacked ? "bar" : "line",
      data: { labels, datasets: data },
      options: {
        animation,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: {
            label: item => item.dataset.label + " · " + (durationAxis ? duration(item.raw * 1000) : counts.format(item.raw)),
          } },
        },
        scales: {
          x: { stacked, grid: { display: false }, ticks: { maxRotation: 0, maxTicksLimit: 8, color: "#536382" } },
          y: { stacked, beginAtZero: true, ticks: durationAxis
            ? { color: "#536382", callback: value => seconds.format(value) + " s" }
            : { color: "#536382", precision: 0 } },
        },
      },
    });
    charts.set(canvasId, chart);
  } else {
    chart.options.animation = animation;
    chart.data.labels = labels;
    chart.data.datasets.forEach((dataset, index) => { dataset.data = data[index].data; });
    chart.update();
  }
}

function render(data) {
  const total = data.total_requests;
  const success = data.successful_requests;
  const { rag, web, hybrid } = data.routes;
  metric("request-count", counts.format(total));
  metric("rag-share", ratio(rag, rag + web + hybrid));
  metric("mean-latency", duration(data.average_latency_ms));
  metric("success-share", ratio(success, total));
  metric("analytics-summary", counts.format(total) + (total === 1 ? " request" : " requests")
    + " · " + counts.format(success) + " successful · " + counts.format(total - success) + " failed");

  const labels = dateLabels(data);
  const rows = data.series;
  const palette = getComputedStyle(view);
  const blue = palette.getPropertyValue("--blue").trim();
  const webColor = palette.getPropertyValue("--web-series").trim();
  const hybridColor = palette.getPropertyValue("--hybrid-series").trim();
  status.textContent = total ? "" : "No requests in this period. Try another period or send a question in Chat.";
  document.getElementById("analytics-results").hidden = false;
  renderChart("sources-chart", labels, [
    { label: "RAG", data: rows.map(row => row.rag), backgroundColor: blue },
    { label: "Web Search", data: rows.map(row => row.web), backgroundColor: webColor },
    { label: "Hybrid", data: rows.map(row => row.hybrid), backgroundColor: hybridColor },
  ], rag + web + hybrid > 0);
  renderChart("latency-chart", labels, [
    { label: "p50", data: rows.map(row => row.p50_ms === null ? null : row.p50_ms / 1000), borderColor: blue, backgroundColor: blue },
    { label: "p95", data: rows.map(row => row.p95_ms === null ? null : row.p95_ms / 1000), borderColor: hybridColor, backgroundColor: hybridColor, borderDash: [5, 4] },
  ], success > 0, true);
  const body = document.querySelector("#analytics-data tbody");
  body.replaceChildren();
  for (const [index, row] of rows.entries()) {
    const tr = body.insertRow();
    const heading = document.createElement("th");
    heading.scope = "row";
    heading.textContent = labels[index];
    tr.append(heading);
    for (const value of [row.rag, row.web, row.hybrid].map(value => counts.format(value)).concat(duration(row.p50_ms), duration(row.p95_ms))) {
      tr.insertCell().textContent = value;
    }
  }
  document.getElementById("analytics-data").hidden = !total;
}

export async function refreshAnalytics() {
  activeRequest?.abort();
  const request = new AbortController();
  activeRequest = request;
  view.setAttribute("aria-busy", "true");
  retry.hidden = true;
  document.getElementById("analytics-results").hidden = true;
  status.textContent = "Loading analytics…";
  try {
    const response = await fetch("/api/analytics?" + new URLSearchParams({ period }), { signal: request.signal });
    if (!response.ok) throw new Error("Analytics unavailable");
    const data = await response.json();
    if (!request.signal.aborted) render(data);
  } catch {
    if (!request.signal.aborted) {
      document.getElementById("analytics-results").hidden = true;
      status.textContent = "Couldn’t load analytics.";
      retry.hidden = false;
    }
  } finally {
    if (!request.signal.aborted) view.setAttribute("aria-busy", "false");
  }
}

export function initAnalytics() {
  const filters = view.querySelectorAll("[data-period]");
  for (const filter of filters) {
    filter.onclick = () => {
      if (period === filter.dataset.period) return;
      period = filter.dataset.period;
      for (const button of filters) button.setAttribute("aria-pressed", String(button === filter));
      refreshAnalytics();
    };
  }
  for (const button of view.querySelectorAll("[data-series]")) {
    button.onclick = () => {
      const chart = charts.get(button.closest(".chart-panel").querySelector("canvas").id);
      const index = Number(button.dataset.series);
      const visible = !chart.isDatasetVisible(index);
      chart.setDatasetVisibility(index, visible);
      button.setAttribute("aria-pressed", String(visible));
      chart.update(motion.matches ? "none" : undefined);
    };
  }
  retry.onclick = refreshAnalytics;
}
