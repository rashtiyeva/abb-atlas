import { datasetId } from "./upload.js";
import { progressText } from "./progress.js";

export class ChatError extends Error {}

function chatError(language, status, code) {
  if (status === 409) return new ChatError(progressText(language, "reconnect"));
  const key = code === "provider_quota_exhausted" ? "quota"
    : status === 504 ? "timeout" : status === 429 ? "busy" : "unavailable";
  return new ChatError(progressText(language, key));
}

function parseEvent(frame) {
  let event;
  const data = [];
  for (const line of frame.split(/\r?\n/)) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (event && data.length) return { event, data: JSON.parse(data.join("\n")) };
  return null;
}

export async function ask(question, conversationId, signal, language, onProgress) {
  const response = await fetch("/api/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ question, conversation_id: conversationId, dataset_id: datasetId }),
    signal,
  });
  if (!response.ok) throw chatError(language, response.status);
  if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    throw chatError(language);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop();
      for (const frame of frames) {
        const message = parseEvent(frame);
        if (!message) continue;
        if (message.event === "answer") return message.data;
        if (message.event === "error") throw chatError(language, message.data.status, message.data.code);
        if (message.event === "progress") onProgress(message.data.stage);
      }
    }
    throw chatError(language);
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
