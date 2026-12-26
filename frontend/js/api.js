export class ChatError extends Error {}

export async function ask(question, conversationId, signal) {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, conversation_id: conversationId }),
    signal,
  });
  if (!response.ok) {
    if (response.status === 503) {
      const body = await response.json().catch(() => null);
      if (body?.detail === "provider_quota_exhausted") {
        throw new ChatError("Answers are unavailable because the API credit balance is exhausted.");
      }
    }
    if (response.status === 429) throw new ChatError("Too many requests. Please try again shortly.");
    if (response.status === 504) throw new ChatError("The request timed out.");
    throw new ChatError("Unable to get an answer.");
  }
  return response.json();
}
