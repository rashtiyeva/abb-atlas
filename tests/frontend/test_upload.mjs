import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { connectDataset, inspectDataset } from "../../frontend/js/upload.js";

const chunk = {
  chunk_id: "f8360229-1598-474b-8057-96abf223f939",
  text: "ABB text",
  metadata: { url: "https://abb-bank.az/" },
};
const file = (text, name = "chunks.jsonl") => new File([text], name);
const jsonl = JSON.stringify(chunk);

test("valid dataset keeps the file and fingerprints the exact bytes", async () => {
  const input = file(jsonl + "\r\n");
  const result = await inspectDataset(input);
  assert.equal(result.file, input);
  assert.equal(result.name, "chunks.jsonl");
  assert.equal(result.chunkCount, 1);
  assert.equal(result.fingerprint, createHash("sha256").update(jsonl + "\r\n").digest("hex").slice(0, 24));
});

test("invalid input reports a clear error before storage", async () => {
  await assert.rejects(inspectDataset(file(jsonl, "source.pdf")), /Choose a .jsonl file/);
  await assert.rejects(inspectDataset(file("\n")), /no chunks/);
  await assert.rejects(inspectDataset(file("\n{")), /Line 2: invalid JSON/);
  await assert.rejects(inspectDataset(file(JSON.stringify({ ...chunk, metadata: {} }))), /source URL/);
  await assert.rejects(inspectDataset(file(jsonl + "\n" + jsonl)), /Line 2: duplicate chunk ID/);
  await assert.rejects(inspectDataset(file(new Uint8Array([255]))), /UTF-8/);
});


test("connection accepts only a ready index for the saved file", async t => {
  const dataset = await inspectDataset(file(jsonl));
  const reply = { status: "ready", fingerprint: dataset.fingerprint };
  const request = t.mock.method(globalThis, "fetch", async () => Response.json(reply));
  await connectDataset(dataset);
  assert.equal(request.mock.calls[0].arguments[1].body, dataset.file);
  reply.status = "failed";
  await assert.rejects(connectDataset(dataset), /Indexing failed/);
  reply.fingerprint = "another file";
  await assert.rejects(connectDataset(dataset), /mismatch/);
});
