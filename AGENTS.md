# ABB Atlas

ABB Atlas ingests archived ABB HTML and PDFs and retrieves source evidence for grounded answers.

## Setup

Use Python 3.12. From the repository root, install dependencies in your virtual environment.

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
```

## Architecture

- Keep archive discovery and downloads in `knowledge_base_service/scraper/crawling`, extraction in `knowledge_base_service/scraper/extraction`, transformations in `knowledge_base_service/scraper/processing`, and persistence in `knowledge_base_service/scraper/storage`.
- Keep chunking and indexing in `knowledge_base_service/rag`, search and ranking in `knowledge_base_service/rag/retrieval`, and benchmarks in `knowledge_base_service/rag/retrieval/evaluation`. Keep the search API in knowledge_base_service and the public chat API and generation in qa_service.
- Keep conversation history, query preparation, and response generation in `qa_service`. Keep their prompts in `qa_service/prompts/`. Use conversation history to resolve references and retrieved evidence to support factual claims.
- Keep CLI modules thin and preserve public contracts. Prefer existing helpers and simple functions. Add abstractions, files, or dependencies only when they solve a concrete requirement.
- Preserve source metadata, document structure, and tables. Keep embeddings, indexes, and retrieval settings compatible. Justify changes to chunking, retrieval, or ranking with evaluation.
- Ground generated answers in retrieved evidence and attribute the sources.

## Code and configuration

- Follow Ruff settings in `pyproject.toml` and match nearby naming conventions. Use descriptive names, focused functions, and type annotations when they clarify contracts. Avoid inline comments in new code. Use docstrings when they add useful documentation.
- Validate inputs at system boundaries and handle specific exceptions at the layer that can respond to them. Remove dead code introduced by the change.
- Prefer the standard library and existing dependencies. Declare runtime dependencies in `requirements.txt` and development dependencies in `requirements-dev.txt`. Keep unrelated versions as they are.
- Read secrets and environment-specific settings through the existing configuration mechanism. Keep local values in the ignored `.env` and document new variables with placeholders in `.env.example`. Keep stable defaults in code and secrets out of source, logs, tests, and error messages.

## Workflow

- Use Impeccable when creating or reviewing ABB Atlas user interfaces.
- Read the closest implementation and tests before editing. Keep the diff focused, preserve existing user changes, and report unrelated issues separately. Clarify only when ambiguity materially affects correctness or scope.
- Use pytest and mirror source directories in tests. Add or update deterministic tests for changed behavior, including relevant failures and edge cases. Mock external services and model calls in unit tests. Preserve the intent of existing assertions.
- Do not commit, push, switch branches, merge, or rebase unless explicitly requested. Stage only task-related files. Keep local configuration, generated datasets, indexes, downloaded models, and temporary artifacts out of Git.

## Verification

Format changed Python files with Ruff, then run lint, tests, and the diff check from the repository root.

```text
python -m ruff format <changed Python files>
python -m ruff check knowledge_base_service qa_service tests
python -m pytest -q
git diff --check
```

When a change can affect search or ranking, run the existing benchmark. It requires the local chunk dataset, a populated Qdrant collection, and the retrieval and reranking models.

```powershell
python -m knowledge_base_service.rag.retrieval.evaluation.hybrid --variations --rerank
```

Audit repository-wide formatting with `python -m ruff format --check knowledge_base_service qa_service tests`. Handle existing formatting drift in a formatting-only change before enforcing the full check in CI.

Report what changed, why, and which checks actually ran. Mention any new dependencies or settings and explain failed or skipped checks and remaining limitations.
