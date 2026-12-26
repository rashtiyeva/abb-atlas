import assert from "node:assert/strict";
import test from "node:test";
import { ask, ChatError } from "../../frontend/js/api.js";
import { questionLanguage } from "../../frontend/js/progress.js";

const encoder = new TextEncoder();

function mockStream(context, ...chunks) {
  context.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "/api/chat/stream");
    assert.equal(options.headers.Accept, "text/event-stream");
    return new Response(new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(chunk);
        controller.close();
      },
    }), { headers: { "content-type": "text/event-stream; charset=utf-8" } });
  });
}

test("language follows the current question and uses conversation language for ambiguous inputs", () => {
  assert.equal(questionLanguage("Какая ставка по кредиту?"), "ru");
  assert.equal(questionLanguage("ABB kreditinin faizi nədir?"), "az");
  assert.equal(questionLanguage("ABB kredit faizi necedir?"), "az");
  assert.equal(questionLanguage("What is the ABB cash loan rate?", "az"), "en");
  assert.equal(questionLanguage("ABB?", "ru"), "ru");
});

test("progress and verified result survive fragmented UTF-8 and network frames", async context => {
  const wire = encoder.encode(": ping\r\n\r\nevent: progress\r\ndata: {\"stage\":\"web\"}\r\n\r\n"
    + "event: answer\ndata: {\"answer\":\"Cavab mənbələrə əsaslanır [1]\"}\n\n");
  mockStream(context, ...Array.from(wire, byte => Uint8Array.of(byte)));
  const progress = [];
  const result = await ask("Salam", null, undefined, "az", stage => progress.push(stage));
  assert.deepEqual(progress, ["web"]);
  assert.equal(result.answer, "Cavab mənbələrə əsaslanır [1]");
});

test("a terminal provider error is localized and the POST is not retried", async context => {
  mockStream(context, encoder.encode("event: error\ndata: {\"status\":504}\n\n"));
  await assert.rejects(ask("?", null, undefined, "ru", () => {}), error =>
    error instanceof ChatError && error.message === "Время ожидания истекло. Попробуйте ещё раз."
  );
  assert.equal(fetch.mock.callCount(), 1);
});

test("a disconnected stream cannot return an unverified answer", async context => {
  mockStream(context, encoder.encode("event: progress\ndata: {\"stage\":\"web\"}\n\n"));
  await assert.rejects(ask("?", null, undefined, "en", () => {}), ChatError);
});
