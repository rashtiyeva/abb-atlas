---
name: abb-qa-eval
description: Evaluate ABB Atlas QA prompts, models, context preparation, and response contracts. Use when preparing QA cases or investigating incorrect answers, statuses, or citations.
---

# ABB Atlas QA evaluation

Use `AGENTS.md` for work limited to scraping, indexing, or ranking. Atlas answers from supplied ABB evidence in archived HTML and PDFs. Treat `captured_at` as the capture date. It cannot confirm that rates, fees, or offers still apply.

## Choose a check

- **Mocked contract checks.** Run `python -m pytest -q tests/qa_service/test_chat_api.py tests/qa_service/test_generation.py`. These cover the JSON contract, failure handling, and citation structure. The test through both ASGI apps mocks retrieval, reranking, and the model.
- **Fixed evidence.** Pass independently verified excerpts to `generate_answer` in `qa_service/generation.py` to isolate prompt or model behavior. Reuse `tests/qa_service/test_generation_evaluation.py`. It currently has four synthetic cases. For an explicitly requested live run, set `RUN_LIVE_GENERATION_EVAL=1` for `python -m pytest -q tests/qa_service/test_generation_evaluation.py`. Restore the flag afterward if you changed the shell environment.
- **End to end.** Use the running Knowledge Base and QA services with a known corpus version and matching Qdrant index. If needed, start them with `python -m uvicorn knowledge_base_service.api:app --port 8001` and `python -m uvicorn qa_service.api:app --port 8000`. Send `{"question": "..."}` to `POST /api/chat` and evaluate the result. Use live model calls only for an explicitly requested live run. Report what you could verify if the environment is unavailable. The repository has no dedicated end-to-end QA runner.

## Prepare and score cases

- For an initial broad run, use about 10–15 manually verified cases across AZ, RU, and EN. For a narrow change, select the cases it can affect.
- Record a stable case ID, question, expected status, required facts, and supporting evidence where an answer is expected. Record the source URL and supporting excerpt, plus the PDF page or capture date when relevant. Use chunk IDs with a fixed corpus. Citation numbers such as `[1]` depend on the order of evidence in the request. Generated paraphrases can vary the questions. Verify expected facts, statuses, and sources independently of the evaluated model.
- Cover similar table rows or columns, amounts and currencies, terms and exceptions, historical terms in a question about today, conflicting sources, insufficient ABB evidence, and questions outside ABB's scope.
- Check `answered`, `insufficient_evidence`, and `out_of_scope` against `has_enough_evidence`. Check the answer language and require no citations for either unanswered status. Record HTTP failures and provider refusals separately.
- For `answered`, check that the response includes the required facts and that each cited excerpt supports the specific claim. Accept equivalent phrasing and localized number formats. Verify amounts, currencies, terms, and conditions against the correct product or table row. Score citation structure and semantic support separately. Use exact checks where suitable and manually review disputed cases.

## Diagnose and report

- For a wrong end-to-end answer, inspect the final `POST /internal/search` results for the same question and corpus. The public `/api/chat` response omits `hits`. Keep its contract intact during diagnosis.
- If the necessary evidence is missing, record a data or retrieval failure. If the evidence was retrieved, check whether generation received it before judging the answer and citation. Leave the cause unconfirmed when observations are insufficient.
- For search changes, follow `AGENTS.md` and run `python -m knowledge_base_service.rag.retrieval.evaluation.hybrid --variations --rerank` when its prerequisites are available. Use Hit@k and MRR for retrieval and the QA cases for answer quality.
- Keep cases, corpus or fixed excerpts, and other settings constant across comparisons. Record the commit or working diff, model, corpus version, evaluation mode, command, per-case outcome, and failure reason. List skips and environment failures separately. Use API search, reranking, and generation timings when latency matters.
- Store raw runs under ignored `data/evaluation/` if needed. When asked to maintain an evaluation log, record a short, verifiable conclusion. Use prior results as a baseline only when their corpus and settings are comparable.
