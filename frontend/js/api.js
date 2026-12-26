export class ChatError extends Error {}

export async function ask(question, conversationId, signal) {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, conversation_id: conversationId }),
    signal,
  });
  if (!response.ok) {
    if (response.status === 504) throw new ChatError("The request timed out.");
    throw new ChatError("Unable to get an answer.");
  }
  return response.json();
}
