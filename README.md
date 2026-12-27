# ABB Atlas

ABB Atlas answers questions about ABB Bank in Azerbaijani, English, and Russian, with citations to archived ABB material and official web sources.

![Python 3.12](https://img.shields.io/badge/Python-3.12-0057C2?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0057C2?logo=fastapi&logoColor=white)
![OpenAI](https://img.shields.io/badge/OpenAI-GPT-0057C2)
![Qdrant](https://img.shields.io/badge/Qdrant-0057C2)
![SQLite](https://img.shields.io/badge/SQLite-0057C2?logo=sqlite&logoColor=white)

---

## Demo


https://github.com/user-attachments/assets/f44a7d30-734a-4a7b-bdd3-99b30fc2abbd


---

## Microservice architecture

ABB Atlas implements two **FastAPI microservices** that communicate over internal **HTTP JSON APIs**.

- **Q&A** (port `8000`) serves the chat UI and API, manages conversations, generates answers with OpenAI GPT, and validates citations.
- **Knowledge Base** (port `8001`) retrieves evidence from the archived ABB corpus and searches official ABB webpages on demand.

The browser receives progress updates and the final answer with citations over **Server-Sent Events (SSE)**.

![ABB Atlas microservice architecture](documents/images/microservice-architecture.png)

---

## Scraper

The scraper checks **Wayback Machine** and **Common Crawl** for URLs from a saved ABB sitemap. The prepared corpus is primarily based on Wayback captures.

![ABB Atlas scraper pipeline from HTML, FAQs, and PDFs to Markdown and chunks.jsonl](documents/images/scraper-pipeline.png)

Markdown preserves headings, FAQs, and tables, while JSONL keeps that content and its source metadata together for chunking and citations.

To rebuild the corpus, supply an ABB sitemap at `data/raw/sitemap.xml`. With the Python dependencies installed, run `index`, `acquire`, `pdfs`, and `build --manifest data/raw/snapshots/archive.json` through [`python -m knowledge_base_service.scraper.cli`](knowledge_base_service/scraper/cli.py). Then run [`python -m knowledge_base_service.rag.cli`](knowledge_base_service/rag/cli.py) to generate `chunks.jsonl`.

---

## Answer routes

### A. RAG

**Retrieval-augmented generation (RAG)** starts with evidence from the archived ABB corpus.

1. **Hybrid retrieval** combines **BM25** for exact terms and **BGE-M3** semantic search in **Qdrant**. **Reciprocal Rank Fusion (RRF)** merges the rankings.
2. A **MiniLM cross-encoder** reranks the candidates.

### B. Web Search

The **web search fallback** runs when archive evidence is insufficient or current terms need verification. A Web Search answer cites ABB web sources.

### C. Hybrid

A **Hybrid** answer cites both index and web evidence. For example, an answer can use the archive for historical terms and an official ABB webpage for the current terms.

---

## Question and Answer Service

- **Context management.** The service uses up to **three recent question–answer pairs** within a **1,200-token history budget** to resolve follow-up references or ask for clarification.
- **Answer generation with Terra.** **LangChain** calls `gpt-6.1-terra` through the **OpenAI Responses API**. **Pydantic** defines the schemas for query decisions and structured answers. The service checks that citations point to retrieved evidence.
- **Terra Fast reduced web-search latency by 44%** in one paired test (9.44 s → 5.32 s).

**Answer behavior**

| Behavior | What the user sees |
| --- | --- |
| **Partial answer** | Atlas answers the supported parts and identifies what remains unverified. |
| **Claim-level grounding** | The model is prompted to cite evidence for each factual claim. |
| **Out of scope** | Atlas explains that the question is outside its scope and invites the user to ask about ABB Bank. |

---

## Storage

- **Qdrant** stores vector embeddings for semantic search across the ABB corpus.
- **SQLite** stores questions, answers, timestamps, and processing timings.

### Data upload

Use **Upload data** to save your own prepared `chunks.jsonl` in the browser. Select **Connect to chat** to index it from the UI, then ask questions using your dataset once it shows **Ready**.

<img width="959" height="468" alt="image" src="https://github.com/user-attachments/assets/cd68658f-dbdb-4d68-8c8a-1633491c16db" />


---

## Analytics

The Chart.js dashboard visualizes interaction counts, cited answer routes, and **p50 and p95 response latency** over time.

<img width="959" height="470" alt="analytics abb atlas" src="https://github.com/user-attachments/assets/31bd6ec5-76a0-435f-9866-61fc40cec417" />

---

## Evaluation

The [retrieval benchmark](knowledge_base_service/rag/retrieval/evaluation/hybrid.py) uses **46 ABB questions** across text, FAQs, and tables. It measures how well the retriever returns known supporting evidence.

| Retrieval method | Hit@5 | MRR@5 |
| --- | ---: | ---: |
| BM25 | 29/46 | 0.527 |
| BGE-M3 dense retrieval | 40/46 | 0.784 |
| Hybrid retrieval | 40/46 | 0.725 |
| Hybrid candidate pool before reranking | 41/46 | 0.729 |
| **Hybrid + MiniLM reranking** | **44/46 (95.7%)** | **0.814** |

---

## Quick Start

> [!NOTE]
> Requires Docker Compose, `OPENAI_API_KEY` in `.env` (see [`.env.example`](.env.example)), and a prepared `data/processed/chunks.jsonl`. The generated corpus is kept outside Git. See [Scraper](#scraper) to rebuild it.

```bash
docker compose up -d --build
```

Open [ABB Atlas](http://localhost:8000) to chat with the indexed ABB dataset or [connect your own dataset](#data-upload).
