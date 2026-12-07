# Project rules

## Keep the project-flow slides current

`docs/slides/project-flow.html` is the project walkthrough deck (visual-explainer slide deck, self-contained HTML, no build step).

Before any commit + push you make in this repo:

1. Check whether the change affects what the deck shows: services/ports/stores, the query flow, MCP tools (count, read-only vs mutating), ingest pipelines, retrieval knobs, eval results (`evals/rag/results_*.json`, `evals/agent/results_*.json`), M5 build-order status, open decisions, or next steps.
2. If it does, edit the affected slides **in place** in that file (no copies, no new deck). Take every number from the repo, never from memory.
3. Re-run the overflow check: open it in headless Edge/Chrome with `--force-prefers-reduced-motion` at 1440×900 and 1280×600 and confirm the console logs `Slide delivery check passed`.
4. Include the updated deck in the same commit, and say in the commit message which slides changed.

If nothing the deck shows changed, leave it alone.

Safety net for pushes made outside Claude: `.githooks/pre-push` warns (never blocks) when pushed commits touch service code, eval results, or `docs/M5_agent_features.md` without touching the deck. Enable once per clone with `git config core.hooksPath .githooks`. When committing the hook, keep it executable: `git add --chmod=+x .githooks/pre-push`.
