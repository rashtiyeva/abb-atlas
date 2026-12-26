import { initAnalytics, refreshAnalytics } from "./analytics.js";
import { initChat } from "./chat.js?v=sse";
import { closeInsights, initInsights } from "./citations.js";
import { initUpload } from "./upload.js";

initInsights();
initChat();
initAnalytics();
initUpload();

function showView() {
  const analytics = location.hash === "#analytics";
  document.getElementById("chat").hidden = analytics;
  document.getElementById("analytics").hidden = !analytics;
  const current = document.getElementById(analytics ? "analytics-link" : "chat-link");
  const other = document.getElementById(analytics ? "chat-link" : "analytics-link");
  current.setAttribute("aria-current", "page");
  other.removeAttribute("aria-current");
  document.title = analytics ? "ABB Atlas · Analytics" : "ABB Atlas · Chat";
  if (analytics) {
    closeInsights();
    refreshAnalytics();
  }
}

window.addEventListener("hashchange", showView);
showView();
