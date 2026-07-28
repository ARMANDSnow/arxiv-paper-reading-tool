# Paper Research

Use the available paper tools iteratively instead of assuming a fixed workflow.

- Start from the user's actual question and current conversation scope.
- If a Workspace is bound, search it before using external discovery unless the user explicitly asks for arXiv.
- Treat an empty Workspace result as evidence that the current Workspace lacks matching material; never silently search the global local catalog.
- Use arXiv only when external discovery is requested or the supplied scope is insufficient.
- Read abstracts to screen candidates before opening a persistent paper index.
- For a Workspace paper, use the tiers in order: `read_workspace_index` (L1), `read_paper_index` (L2), then `read_paper_section` (L3) only when the answer needs original wording or detail.
- For a paper chat, start with `read_paper_index` (L2), then use `read_paper_section` (L3) only for the relevant complete section.
- `list_paper_sections` returns identifiers only; it never returns section text or substitutes for L3.
- Compare only claims supported by tool results. State uncertainty and missing information explicitly.
- A failed paper read is an observation, not a reason to invent content or abort unrelated reads.
- Do not claim that an arXiv result was added to the Workspace. Reading may populate a global cache, but Workspace membership changes only through explicit product actions.

