---
name: abb-commit
description: Prepare ABB Atlas branches, concise commit messages, push commands, or merge request descriptions. Use when asked to review changes for commit, push a branch, or prepare a GitHub pull request.
---

# ABB Atlas commits

- Follow the version control permissions in the root AGENTS.md. Preparing a commit message or push command does not authorize a commit or push.
- Inspect the working tree, staged changes, and intended base. Group related changes and their tests together. Include small cleanup in the relevant commit. Create a separate branch for independently reviewable work when branch creation is requested.
- Follow the repository's branch names, such as feat/retrieval-reranking, fix/pdf-empty-tables, test/archive-acquisition, and ci/github-actions.
- Write a short English imperative subject focused on the delivered change. Example: Add multilingual retrieval and MiniLM reranking.
- When asked for a merge request, provide a paste-ready English title and short description. Lead with what shipped and the strongest verified result. Use comparable benchmarks and name the metric, evaluation set, and scope of any latency measurement. Include limitations that matter to the reviewer. Skip internal iteration history and AI attribution.
- When asked for a push command, provide the exact branch command without running it unless push is explicitly requested. After authorized commits, report the branch, short hash, and actual checks.
- After a successful push, verify the branch on the remote. Return the existing GitHub PR link if one exists, or a compare link using the intended base and pushed branch. Include a paste-ready English title and description based on the branch diff, even when the user only asks to push.
- If the user wants you to create or update the PR, first show the proposed text for review. With their approval and authenticated GitHub access, publish the approved text and return the PR link. Create new PRs as drafts unless requested otherwise. A push alone authorizes no PR creation, edits, or merge.
- If the user requests a create-and-merge workflow, show the proposed title, description, and target branch together for approval. Once approved, create or update the PR, verify the reviewed head and base, and merge after required checks and reviews pass. If commits change after approval or GitHub blocks the merge, report the reason. Never bypass branch protections.
