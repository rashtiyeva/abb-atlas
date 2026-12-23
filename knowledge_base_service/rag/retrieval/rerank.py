import re
from functools import lru_cache

import numpy as np
from huggingface_hub import snapshot_download
from onnxruntime import InferenceSession, SessionOptions
from tokenizers import Tokenizer

from knowledge_base_service.scraper.config import ScraperConfig

MODEL = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
MODEL_FILE = "onnx/model_quint8_avx2.onnx"
RETRIEVAL_DEPTH = 30
RERANK_CANDIDATES = 10
FINAL_LIMIT = 5
WINDOW_SIZE = 256
OVERLAP = 48
MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\(https?://[^)]*\)")


@lru_cache(maxsize=1)
def load_model():
    directory = ScraperConfig().data_dir / "models" / MODEL
    files = ["tokenizer.json", MODEL_FILE]
    if not all((directory / name).is_file() for name in files):
        snapshot_download(MODEL, allow_patterns=files, local_dir=directory)
    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    options = SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    session = InferenceSession(
        str(directory / MODEL_FILE),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    return tokenizer, session


def windows(tokens, size, overlap):
    for start in range(0, max(1, len(tokens)), size - overlap):
        end = start + size
        yield tokens[start:end]
        if end >= len(tokens):
            break


def diversify(ranked, limit):
    seen = set()
    selected = []
    deferred = []
    for hit in ranked:
        metadata = hit["metadata"]
        key = (
            metadata.get("url")
            or metadata.get("file")
            or metadata.get("doc_id")
            or hit["chunk_id"],
            metadata.get("content_type"),
            metadata.get("page_number"),
        )
        if key in seen:
            deferred.append(hit)
        else:
            seen.add(key)
            selected.append(hit)
    return (selected + deferred)[:limit]


def rerank(question, candidates, limit=FINAL_LIMIT):
    if not candidates:
        return []
    tokenizer, session = load_model()
    question_ids = tokenizer.encode(question, add_special_tokens=False).ids
    bos = tokenizer.token_to_id("<s>")
    eos = tokenizer.token_to_id("</s>")
    question_ids = question_ids[: WINDOW_SIZE - 4 - OVERLAP - 1]
    prefix = [bos, *question_ids, eos, eos]
    text_budget = WINDOW_SIZE - len(prefix) - 1
    ranked = []
    for hit in candidates:
        text = MARKDOWN_LINK.sub(r"\1", hit["text"])
        token_ids = tokenizer.encode(text, add_special_tokens=False).ids
        best = float("-inf")
        for window in windows(token_ids, text_budget, OVERLAP):
            ids = np.asarray([[*prefix, *window, eos]], dtype=np.int64)
            logits = session.run(
                ["logits"], {"input_ids": ids, "attention_mask": np.ones_like(ids)}
            )[0]
            best = max(best, float(logits.item()))
        ranked.append({**hit, "rerank_score": best})
    ranked.sort(key=lambda hit: hit["rerank_score"], reverse=True)
    return diversify(ranked, limit)
