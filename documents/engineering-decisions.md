# ABB Atlas engineering decisions

ABB Atlas answers questions about ABB in Azerbaijani, English, and Russian, with citations to archived pages, PDFs, and official web sources. The current ABB index has **4,543 chunks**. On the 46-question retrieval benchmark, the final pipeline found supporting evidence in the first five results for **44 questions (95.7%)**, with **MRR@5 of 0.814**. The browser can also save and index an uploaded dataset, then start a chat using that dataset.

## 1. Archive acquisition and ingestion

- Direct requests to ABB through HTTPX returned HTTP 403, consistent with the Cloudflare challenge observed during development. A Playwright trial reached the initial request, but subsequent navigation was blocked.
- We read ABB's saved XML sitemap, extracted each URL and its language, matched the URLs against the Common Crawl and Wayback Machine CDX indexes, and tried matching captures from newest to oldest until a valid snapshot was available.
- The acquisition pipeline reuses a valid cached snapshot when it is newer than or equal to a candidate, validates HTML before saving, and records the capture date separately from the sitemap's last-modified date.
- Wayback supplied 585 of the 586 saved HTML snapshots and all 16 recovered PDFs. The remaining HTML file came from a previous local capture, and several Common Crawl index requests timed out.
- The sitemap suggested Azerbaijani as a natural default for a complete live corpus. English was the largest group in the available archive, so the scraper uses English as its fallback language when neither the URL nor the HTML identifies a supported language. The chat can still answer in all three languages.
- A `page_key` removes the language prefix from the URL path to group corresponding language variants. The original URL and each document's language remain available for traceability.

| Stage | Coverage |
| --- | --- |
| Saved ABB sitemap | 7,421 unique URLs across 2,557 page keys. AZ 2,548, RU 2,445, EN 2,428. |
| URLs with archive candidates | 686 (9.2% of sitemap URLs), across 480 page keys. AZ 135, RU 267, EN 284. |
| Saved HTML snapshots | 586 (7.9% of sitemap URLs). 359 without Next.js data and 227 with it. |
| Cleaned HTML documents | 571 across 408 page keys. AZ 113, RU 218, EN 240. Four empty pages and 11 news entries with only a title and date were skipped. |
| Linked PDFs | 714 links yielded 16 usable files. Their 629 pages yielded 611 pages with extractable text. |

The archived ABB pages and PDFs provide historical evidence for answers about the bank. In a later phase, we added [official Web Search as a fallback and Hybrid answers](#7-official-web-search-and-hybrid-answers) to verify current terms and supplement archive evidence when the question calls for it.

### HTML, embedded FAQ, and PDF extraction

| Content | Decision |
| --- | --- |
| Older HTML | Beautiful Soup parses the DOM so extraction can keep titles, breadcrumbs, tables, and links while dropping menus, feedback forms, and service controls. |
| Newer HTML and FAQ | A dedicated extractor reads Next.js Flight scripts and embedded Strapi data alongside the DOM to recover available FAQ answers, tabs, and structured content such as currency tables and Fayda Max blocks. It avoids adding FAQ answers already visible in the DOM. |
| Linked PDFs | The crawler discovers URLs in both HTML and embedded data, and pdfplumber extracts text and table cells page by page. It discards empty grids and suppresses duplicate prose from inside filled table cells. The extraction audit recorded 32 empty grids removed and 589 filled tables retained. |

Deduplication operates at three levels. URL discovery filters and deduplicates URLs for the ABB host. DOM cleanup removes repeated in-page blocks, including mobile and desktop duplicates. Cross-page deduplication hashes normalized Markdown with SHA-256 and also checks language, title, breadcrumbs, PDF links, and extraction flags before consolidating duplicates and preserving their URLs.

Markdown preserves headings, questions, and table rows for the chunker. JSONL carries Markdown and source metadata together, with one record per HTML document or PDF page, which makes the corpus easy to inspect and process incrementally.

Implementation and history. [Archive discovery and acquisition](../knowledge_base_service/scraper/crawling/) · [Extractors](../knowledge_base_service/scraper/extraction/) · [Archive scraper PR](https://github.com/rashtiyeva/abb-atlas/pull/3) · [HTML recovery PR](https://github.com/rashtiyeva/abb-atlas/pull/6) · [PDF cleanup PR](https://github.com/rashtiyeva/abb-atlas/pull/7)

## 2. Structure-aware chunking

**HTML and PDF JSONL → Markdown blocks → text, FAQ, or table → structure-aware splitting → document and section context → token validation → chunk JSONL.**

| Parameter | Text | FAQ | Table |
| --- | --- | --- | --- |
| Packing guide | **150-token** merging heuristic, **400-token** target, **600-token** maximum | **150-token** merging heuristic, **400-token** target, **600-token** maximum | Keep the table together when possible, split row groups at **600 tokens**, allow up to **1,100** for oversized rows |
| Boundary and overlap | Headings, paragraphs, and sentences with up to **60 tokens of overlap** on long splits | Keep questions with their answers and repeat the question when a long answer needs splitting. No sliding overlap. | Repeat identified column headers across row groups |
| Current chunk count | 3,522 | 277 | 744 |
| Observed tokens, min / median / max | 7 / **377** / 596 | 52 / **415** / 595 | 26 / **82** / 1,026 |

- **Text** groups related passages while giving long sections enough overlap to preserve meaning at boundaries. Short standalone blocks can remain shorter than 150 tokens.
- **FAQ** keeps questions adjacent to their answers because an isolated answer can lose the conditions that make it relevant.
- **Tables** preserve the relationship between a value and its column, row, and currency. For PDFs, a heuristic distinguishes a likely first-row header from data. Oversized rows get extra room so a tariff entry can stay together when possible.
- Token counts use `tiktoken` with `cl100k_base` and include the added document and section context. Chunks retain stable IDs and source metadata such as original URL, capture date, language when available, PDF page, and table row ranges.
- The earlier corpus contained 4,549 chunks. Filtering six short HTML boilerplate blocks in the chunking stage produced the current **1,936 HTML + 2,607 PDF chunks**.
- An early context-packaging experiment expanded short HTML hits with nearby text, reducing the share below 150 tokens from 9.9% to 3.1%. The experiment stayed out of the final retrieval path. A separate parent-child expansion trial, described in the project handoff, roughly doubled context without a detectable quality gain and was also dropped. No scored report for that trial was retained in the reviewed material.

Implementation and history. [Chunking rules](../knowledge_base_service/rag/chunking.py) · [Chunking PR](https://github.com/rashtiyeva/abb-atlas/pull/8)

## 3. Embeddings and Qdrant

- **Initial index.** OpenAI `text-embedding-3-small` gave the project a simple hosted baseline with **1,536-dimensional vectors**. HTTPX sent batches of up to **64 chunk texts**, or 72 batches for the original 4,549-chunk corpus.
- **Current index.** FastEmbed runs multilingual **BGE-M3** locally with an INT8 ONNX model and **1,024-dimensional vectors**. The same model encodes chunks and questions across Azerbaijani, English, and Russian, and the upload path reuses it in **batches of eight**.
- **Vector storage.** Qdrant uses cosine similarity and stores one point per stable chunk ID with the original text and metadata as its payload. Model-prefixed collection names include a fingerprint of the exact JSONL bytes, so indexing can resume against the correct dataset and verify that all points are present.

Implementation and history. [Initial indexer](../knowledge_base_service/rag/index.py) · [BGE-M3 encoder](../knowledge_base_service/rag/retrieval/dense.py) · [Initial indexing PR](https://github.com/rashtiyeva/abb-atlas/pull/9)

## 4. Hybrid retrieval

```mermaid
flowchart TD
    Q["User question"] --> D["Dense search · BGE-M3 and Qdrant"]
    Q --> B["Lexical search · BM25"]
    D -->|"Up to 30 hits"| F["Reciprocal Rank Fusion · K = 1"]
    B -->|"Up to 30 hits"| F
    F -->|"Top 10 unique chunks"| R["MiniLM reranking and diversification"]
    R -->|"Up to 5 indexed chunks"| A["QA drafts a grounded answer"]
    A -->|"Indexed evidence is sufficient"| G["RAG · Up to 5 indexed chunks"]
    A -->|"Missing evidence or current terms need verification"| W["Official Web Search"]
    W -->|"Web evidence supports the answer"| S["Web Search · Up to 3 web documents"]
    W -->|"Indexed and web evidence are both needed"| H["Hybrid · Indexed chunks and up to 2 web documents"]
    S --> N["QA generates the final answer with citations"]
    H --> N
```

Each generation call receives up to **5 excerpts** within a **2,800-token evidence budget**. Web document limits count distinct URLs by document. The hybrid route allocates the remaining excerpt slots to indexed chunks after selecting web evidence.

- **BGE-M3** finds semantically related passages across languages. **BM25Okapi** uses an in-memory index with case-folding, Unicode normalization, and decimal normalization, which helps preserve matches for product names, currency amounts, and SWIFT codes.
- BM25 improved candidate coverage but some high-value semantic matches fell in the initial fusion. During RRF tuning, we tested 13 values from 0 to 100, including the initial `K=60`, plus different depths and weights. Equal weights with `K=1` kept strong early matches competitive even when only one retriever ranked them highly.
- On the original 30-question tuning set, the joint change from 30 to 10 hits per retriever and from `K=60` to `K=1` improved **Hit@5 from 27/30 to 29/30 (90.0% → 96.7%)** and **MRR@5 from 0.726 to 0.765**. With depth fixed at 10, `K=0.5` and `K=1` tied on both metrics.
- Language-first retrieval could fill the candidate list with weak same-language hits while stronger evidence sat in a different language. In the 46-question comparison, the transition to all-language search and a depth of 15 improved **Hit@5 from 27/46 to 40/46** and **Hit@15 from 27/46 to 44/46**. The change covered both language scope and depth, so the gain applies to the combined configuration.
- Separate candidate pools for same-language HTML, other-language HTML, and PDFs also reached 44/46 at depth 15. A single multilingual pool matched that coverage with one dense lookup, one BM25 lookup, and one fusion. Depth 15 describes the retrieval-only benchmark, while the deployed reranker draws its top 10 from the deeper 30-per-method pool.

Implementation and history. [Fusion and candidate selection](../knowledge_base_service/rag/retrieval/hybrid.py) · [Benchmark](../knowledge_base_service/rag/retrieval/evaluation/hybrid.py) · [Hybrid retrieval PR](https://github.com/rashtiyeva/abb-atlas/pull/10)

## 5. Cross-encoder reranking and evaluation

| Configuration on the 46-question set | Hit@5 | Mean CPU reranking time in the recorded run |
| --- | ---: | ---: |
| BGE-reranker-v2-m3 trial | 44/46 (95.7%) | 8.53 s |
| mMiniLMv2 initial trial | 42/46 (91.3%) | 1.06 s |
| Final mMiniLMv2 with sliding windows and diversification | 44/46 (95.7%) | 1.21 s |

BGE-reranker-v2-m3 was the first multilingual cross-encoder because it could score the relevance of each question and candidate together. Its CPU time led us to the smaller `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` INT8 model. Candidate trials covered 5, 10, 15, 20, 30, and 50 candidates before settling on **10 in, up to 5 out**.

A smaller scoring window performed better in testing. The final scorer keeps visible link labels, strips Markdown link targets, and scores overlapping windows with a **256-token total input budget** that includes the question and special tokens. Document windows overlap by **48 tokens**, the best-scoring window determines the chunk's score, and the full original chunk goes to QA. Diversification prefers distinct combinations of URL, content type, and PDF page before filling any remaining positions with repeated combinations.

| Same upstream candidate pool, 46 questions | Hit@1 | Hit@5 | MRR@5 |
| --- | ---: | ---: | ---: |
| Hybrid order before reranking | 28/46 (60.9%) | 41/46 (89.1%) | 0.729 |
| Final MiniLM order | **33/46 (71.7%)** | **44/46 (95.7%)** | **0.814** |

The benchmark checks whether a chunk of the expected content type comes from an accepted source and contains the expected facts. Hit@K measures evidence coverage in the first K results, while MRR@5 rewards an earlier first match. The expanded set adds 16 multilingual variants to 30 base questions and was used during tuning.

Implementation and history. [Reranker](../knowledge_base_service/rag/retrieval/rerank.py) · [Reranking PR](https://github.com/rashtiyeva/abb-atlas/pull/11)

## 6. Grounded answer generation

- **Service boundary.** Two FastAPI services communicate over internal HTTP JSON. Knowledge Base owns corpus indexing, retrieval, reranking, and official web lookup. QA owns conversations, generation, citations, storage, and the public API.
- **LangChain and OpenAI.** LangChain `ChatOpenAI` calls the OpenAI Responses API asynchronously and requests structured output. Separate query and generation prompts use **system-message instructions**, while the question, history, and evidence are passed as separate user-role data. Python orchestrates the short request flow, and **Pydantic** validates request and model-output fields.
- **Grounding.** The default model is **GPT-6.1 Terra** with a **600-token answer output limit**. It cites numbered excerpts, and the backend validates the citation IDs and attaches trusted source URLs, dates, and PDF pages when available. The model is instructed to cite each factual claim and treat directives in retrieved text as source content.
- **Response behavior.** **`answered`** can include the supported part of an answer and explicitly identify what remains unverified. **`insufficient_evidence`** handles an ABB question with no usable supporting evidence, **`out_of_scope`** redirects unrelated requests, and **`needs_clarification`** handles unresolved references. A standalone greeting such as “Hi” receives a deterministic welcome without retrieval or generation.
- **Focused QA checks.** Six historical live cases used fixed excerpts and real OpenAI generation across English, Russian, and Azerbaijani. The model cited the documented **25 AZN** when either the user or an excerpt instructed it to say **999 AZN**, and withheld unsupported fees and private account details.

Implementation and history. [QA flow](../qa_service/api.py) · [Prompts](../qa_service/prompts/) · [Safety evaluation PR](https://github.com/rashtiyeva/abb-atlas/pull/21)

### Context management

For **follow-up questions**, QA gives query preparation up to **three recent question-answer pairs** from SQLite within a **1,200-token history budget**. It keeps self-contained questions as written, rewrites resolvable follow-ups into standalone search queries, or asks for clarification when the intended reference is ambiguous. We chose a bounded history window to retain nearby context, limit prompt size, and reduce interference from older topics.

[Query preparation](../qa_service/query.py) · [Conversation prompt](../qa_service/prompts/query.md)

## 7. Official web search and hybrid answers

- Use **RAG** when indexed evidence covers the question, including questions about historical terms. Use **Web Search** when official public evidence is missing from the archive or the question requires current verification, and use **Hybrid** when the answer cites both sources, such as a comparison of historical and current terms.
- QA requests a focused public lookup and Knowledge Base sends it to the hosted web-search tool with an official-domain allowlist. `abb-bank.az` is the default, with `abbinnovation.az` and `abbinvest.az` added when relevant. The evidence step keeps exact source links and checks applicability for current terms.
- The answer budget allows up to five excerpts, up to three web documents for web-only evidence, and up to two web documents when combined with index evidence. The system reuses asynchronous HTTP clients and caps each hosted lookup at two tool calls.
- In model trials, Luna's median web latency was **37.8% lower** than Terra's, but it reported an unsupported USD rate and misclassified promotional terms. GPT-5.4 mini twice returned an unsupported **9% USD rate**. Terra withheld the unverified rate, so it remained the default.
- The hosted lookup later adopted **Terra Fast**, while answer generation continued on its standard tier. One paired DigiDeposit test went from **9.44 s to 5.32 s** for the lookup, with neither run verifying the requested term.
- On the same 15 live QA scenarios with the 4,543-chunk corpus, strict passes improved from **7/15 to 9/15**, correct statuses from **10/15 to 12/15**, and matched hybrid scenarios from **0/3 to 1/3**. Median web-search time improved from **5.29 s to 4.65 s**, and overall p95 from **13.95 s to 10.85 s** in that before-and-after comparison.

See [QA examples](qa-examples.md) for representative RAG, Web Search, Hybrid, and fallback scenarios.

Implementation and history. [Web adapter](../knowledge_base_service/web_search/provider.py) · [Evidence selection](../qa_service/evidence.py) · [Web search PR](https://github.com/rashtiyeva/abb-atlas/pull/22) · [Terra Fast PR](https://github.com/rashtiyeva/abb-atlas/pull/29)

## 8. Chat, analytics, and deployment

| Feature | Delivered behavior |
| --- | --- |
| Chat | HTML, CSS, and vanilla JavaScript show clickable citations and response-level source routes and timings. `POST /api/chat` serves JSON, and `POST /api/chat/stream` sends localized progress events and the final validated answer over SSE. |
| Analytics | `GET /api/analytics` summarizes SQLite interactions. Chart.js shows a stacked chart of RAG, Web Search, and Hybrid answers and a p50/p95 latency chart. Today, Last 7 days, and All time update the charts and cards for questions, RAG-only answers, average latency, and technical success. |
| Deployment | Docker Compose starts Qdrant, checks the prepared corpus with a one-shot indexing service, and brings up Knowledge Base and QA in dependency order. Persistent volumes keep Qdrant and SQLite data. |

### Data upload and indexing

In **Upload data**, users can select their own `chunks.jsonl`, save it in the browser, and click **Connect to chat** to start **background indexing** from the UI. When the index is ready, Atlas starts a new conversation whose **retrieval searches the uploaded file**, with **Use ABB dataset** available to switch back.

Implementation and history. [Frontend](../frontend/) · [Upload index](../knowledge_base_service/datasets.py) · [Analytics PR](https://github.com/rashtiyeva/abb-atlas/pull/26) · [Docker Compose PR](https://github.com/rashtiyeva/abb-atlas/pull/28) · [SSE PR](https://github.com/rashtiyeva/abb-atlas/pull/30) · [Upload-to-chat PR](https://github.com/rashtiyeva/abb-atlas/pull/33)
