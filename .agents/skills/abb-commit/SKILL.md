---
name: abb-commit
description: Prepare ABB Atlas branches, concise commit messages, push commands, or merge request descriptions. Use when asked to review changes for commit or prepare a Git handoff.
---

# ABB Atlas commits

- Follow the version control permissions in the root AGENTS.md. Preparing a commit message or push command does not authorize a commit or push.
- Inspect the working tree, staged changes, and intended base. Group related changes and their tests together. Include small cleanup in the relevant commit. Create a separate branch for independently reviewable work when branch creation is requested.
- Follow the repository's branch names, such as feat/retrieval-reranking, fix/pdf-empty-tables, test/archive-acquisition, and ci/github-actions.
- Write a short English imperative subject focused on the delivered change. Example: Add multilingual retrieval and MiniLM reranking.
- When asked for a merge request, provide a paste-ready English title and short description. Lead with what shipped and the strongest verified result. Use comparable benchmarks and name the metric, evaluation set, and scope of any latency measurement. Include limitations that matter to the reviewer. Skip internal iteration history and AI attribution.
- When asked for a push command, provide the exact branch command without running it unless push is explicitly requested. After authorized commits, report the branch, short hash, and actual checks.
