const DATABASE = "abb-atlas-datasets";
const STORE = "datasets";
const KEY = "saved";
const MAX_BYTES = 32 * 1024 * 1024;
const CHUNK_ID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const number = new Intl.NumberFormat("en");

export async function inspectDataset(file) {
  if (!file.name.toLowerCase().endsWith(".jsonl")) {
    throw new Error("Choose a .jsonl file.");
  }
  if (file.size > MAX_BYTES) {
    throw new Error("Choose a file of 32 MB or less.");
  }

  const bytes = await file.arrayBuffer();
  let content;
  try {
    content = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    throw new Error("Save the JSONL file as UTF-8 and try again.");
  }

  const ids = new Set();
  for (const [index, line] of content.split(/\r?\n/).entries()) {
    if (!line.trim()) continue;
    const prefix = "Line " + (index + 1) + ": ";
    let row;
    try {
      row = JSON.parse(line);
    } catch {
      throw new Error(prefix + "invalid JSON.");
    }
    const metadata = row?.metadata;
    if (typeof row?.chunk_id !== "string" || !CHUNK_ID.test(row.chunk_id)
      || typeof row.text !== "string" || !row.text.trim()
      || !metadata || Array.isArray(metadata) || typeof metadata !== "object"
      || typeof metadata.url !== "string" || !URL.canParse(metadata.url)
      || !["https:", "http:"].includes(new URL(metadata.url).protocol)) {
      throw new Error(prefix + "expected a chunk ID, non-empty text and a source URL.");
    }
    const id = row.chunk_id.toLowerCase();
    if (ids.has(id)) throw new Error(prefix + "duplicate chunk ID.");
    ids.add(id);
  }
  if (!ids.size) throw new Error("The file has no chunks.");

  const hash = await crypto.subtle.digest("SHA-256", bytes);
  const fingerprint = Array.from(new Uint8Array(hash).slice(0, 12), value =>
    value.toString(16).padStart(2, "0")
  ).join("");
  return { file, name: file.name, size: file.size, chunkCount: ids.size, fingerprint };
}

function storeDataset(update) {
  return new Promise((resolve, reject) => {
    const opening = indexedDB.open(DATABASE, 1);
    opening.onerror = () => reject(opening.error);
    opening.onupgradeneeded = () => opening.result.createObjectStore(STORE);
    opening.onsuccess = () => {
      const db = opening.result;
      try {
        const transaction = db.transaction(STORE, update === undefined ? "readonly" : "readwrite");
        const store = transaction.objectStore(STORE);
        const operation = update === undefined ? store.get(KEY)
          : update === null ? store.delete(KEY) : store.put(update, KEY);
        transaction.oncomplete = () => { db.close(); resolve(operation.result); };
        transaction.onabort = () => { db.close(); reject(transaction.error); };
      } catch (error) {
        db.close();
        reject(error);
      }
    };
  });
}

function describe(dataset) {
  const size = dataset.size / (1024 * 1024);
  const formatted = size >= 1 ? size.toFixed(1) + " MB"
    : Math.max(1, Math.ceil(dataset.size / 1024)) + " KB";
  const unit = dataset.chunkCount === 1 ? " chunk" : " chunks";
  return dataset.name + " · " + number.format(dataset.chunkCount) + unit + " · " + formatted;
}

export let datasetId;

export async function connectDataset(dataset) {
  const response = await fetch("/api/dataset", {
    method: "POST",
    headers: { "Content-Type": "application/x-ndjson" },
    body: dataset.file,
    signal: AbortSignal.timeout(60000),
  });
  if (response.status === 409) throw new Error("Another file is indexing. Try again shortly.");
  if (!response.ok) throw new Error("Couldn’t start indexing. Please try again.");
  let job = await response.json();
  if (job.fingerprint !== dataset.fingerprint) throw new Error("File mismatch. Choose the file again.");
  while (job.status === "indexing") {
    await new Promise(resolve => setTimeout(resolve, 1500));
    const result = await fetch("/api/dataset/" + dataset.fingerprint, {
      cache: "no-store",
      signal: AbortSignal.timeout(10000),
    });
    if (!result.ok) throw new Error("Couldn’t check the index. Reconnect to retry.");
    job = await result.json();
  }
  if (job.status !== "ready") throw new Error("Indexing failed. Check the file and reconnect.");
}

export function initUpload() {
  const dialog = document.getElementById("upload");
  const picker = document.getElementById("dataset-file");
  const choose = document.getElementById("choose-dataset");
  const save = document.getElementById("save-dataset");
  const remove = document.getElementById("remove-dataset");
  const preview = document.getElementById("upload-preview");
  const status = document.getElementById("upload-status");
  const defaultState = document.getElementById("dataset-state");
  const savedPanel = document.getElementById("saved-dataset");
  const connect = document.getElementById("connect-dataset");
  const useDefault = document.getElementById("use-default");
  const opener = document.getElementById("open-upload");
  let active;
  let saved;
  let candidate;

  function showSaved() {
    savedPanel.hidden = !saved;
    const matchesDefault = saved && active && active.fingerprint === saved.fingerprint;
    useDefault.hidden = !datasetId;
    remove.hidden = !saved || Boolean(datasetId);
    connect.hidden = !saved || Boolean(datasetId) || matchesDefault || Boolean(candidate);
    save.hidden = Boolean(saved && !candidate);
    if (active) defaultState.textContent = datasetId ? "Available" : "Active";
    if (!saved) return;
    document.getElementById("saved-name").textContent = describe(saved);
    document.getElementById("saved-state").textContent = datasetId ? "Active"
      : matchesDefault ? "Matches active index" : "Saved";
  }

  function switchDataset(id) {
    datasetId = id;
    opener.querySelector("span").textContent = id ? "File connected" : "Upload data";
    opener.setAttribute("aria-label", id ? "Connected dataset: " + saved.name : "Upload data");
    opener.classList.toggle("connected", Boolean(id));
    document.getElementById("reset").click();
    location.hash = "chat";
    showSaved();
  }

  connect.onclick = async () => {
    setBusy(true);
    status.textContent = "Indexing… You can keep chatting until the file is ready.";
    try {
      await connectDataset(saved);
      switchDataset(saved.fingerprint);
      status.textContent = "Ready. Your new chat uses the saved file.";
    } catch (error) {
      status.textContent = error instanceof TypeError || error.name === "TimeoutError"
        ? "Connection interrupted. Reconnect to retry." : error.message;
    } finally {
      setBusy(false);
    }
  };

  useDefault.onclick = () => {
    switchDataset(undefined);
    status.textContent = "Your new chat uses the ABB dataset.";
    setBusy(false);
  };

  async function refreshIndex() {
    active = null;
    defaultState.textContent = "Checking index…";
    showSaved();
    try {
      const response = await fetch("/api/dataset", { signal: AbortSignal.timeout(5000) });
      if (!response.ok) throw new Error("Index unavailable");
      active = await response.json();
      document.getElementById("default-dataset").textContent =
        active.name + " · " + number.format(active.chunk_count) + " chunks";
      defaultState.textContent = "Active";
    } catch {
      defaultState.textContent = "Index status unavailable";
    }
    showSaved();
  }

  function clearCandidate() {
    picker.value = "";
    candidate = null;
    preview.hidden = true;
    preview.textContent = "";
    save.disabled = true;
  }

  function setBusy(busy) {
    showSaved();
    connect.disabled = busy;
    choose.hidden = Boolean(datasetId);
    choose.disabled = busy;
    remove.disabled = busy;
    save.disabled = busy || !candidate;
  }

  opener.onclick = async () => {
    dialog.showModal();
    if (choose.disabled || datasetId) return;
    setBusy(true);
    status.textContent = "";
    try {
      [saved] = await Promise.all([storeDataset(), refreshIndex()]);
      showSaved();
    } catch {
      status.textContent = "Browser storage is unavailable.";
    } finally {
      setBusy(false);
    }
  };
  choose.onclick = () => picker.click();
  picker.onchange = async () => {
    const file = picker.files[0];
    if (!file) return;
    clearCandidate();
    setBusy(true);
    status.textContent = "Checking file…";
    try {
      candidate = await inspectDataset(file);
      preview.textContent = describe(candidate);
      preview.hidden = false;
      status.textContent = "File checked. Save it to keep a copy in this browser.";
    } catch (error) {
      status.textContent = error instanceof Error ? error.message : "Couldn’t read the file.";
    } finally {
      setBusy(false);
    }
  };

  save.onclick = async () => {
    if (!candidate) return;
    setBusy(true);
    status.textContent = "Saving dataset…";
    try {
      await storeDataset(candidate);
      saved = candidate;
      clearCandidate();
      showSaved();
      status.textContent = "Dataset saved in this browser.";
    } catch {
      status.textContent = "Couldn’t save the dataset. Check your browser storage and try again.";
    } finally {
      setBusy(false);
    }
  };

  remove.onclick = async () => {
    setBusy(true);
    try {
      await storeDataset(null);
      saved = null;
      showSaved();
      status.textContent = "Saved file removed from this browser.";
      choose.disabled = false;
      choose.focus();
    } catch {
      status.textContent = "Couldn’t remove the saved file.";
    } finally {
      setBusy(false);
    }
  };
}
