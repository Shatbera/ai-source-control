# AI Source Control

## Product vision

**Merge your work confidently without accidentally losing important changes.**

The long-term goal is a complete, production-quality desktop Git client for developers and teams, comparable to GitHub Desktop or Fork, with deeply integrated AI. Repository-aware conflict resolution is the first differentiating feature. Git performs the standard merge first. When conflicts remain, AI analyzes what each branch changed, proposes a resolution that preserves compatible behavior, and explains ambiguous choices in terms of what the software should do. Developers inspect the proposed code changes and verification results before deciding whether to apply them.

The desktop client will support standard Git operations, repository-wide code understanding, semantic conflict detection, automated verification, and safe recovery. Success means reducing manual conflict resolution work while preserving compatible changes, surfacing ambiguity, and keeping developers in control. The project is both a practical AI engineering portfolio project and a potential commercial product. See [the full product vision](product.md).

## December 25, 2026 milestone

The intermediate deliverable is an interactive, end-to-end demonstration of a repository-aware merge engine built on Git, with a Python CLI as the primary interface.

- Detect unresolved Git conflicts and inspect the base, ours, and theirs versions. Use hybrid RAG (retrieval-augmented generation) to combine evidence from structural lookup, lexical search, and semantic retrieval.
- Let the model call repository inspection tools and use the results to guide further investigation. Manage the context and token budget across retrieval and tool calls, and surface missing evidence when the investigation ends.
- Show the proposed diff, explain how it preserves compatible changes, and surface choices that require developer input. Run automated verification in isolation, show the results, and require explicit developer approval before applying any proposal.
- Keep Git operations, retrieval, model and tool orchestration, verification, and approval modular so they can evolve and support a desktop interface. Produce reproducible evaluation results against preserved baselines and demonstrate the full workflow in a disposable Git repository.

If time permits, begin a minimal desktop interface for inspecting a conflict, reviewing the proposed diff and verification results, and deciding whether to apply the proposal. Protect correctness and evaluation quality when deciding whether to start this work.

## Development and learning

The developer has five years of professional software engineering experience, including C# and Unity, and is transitioning into AI engineering. The goal is to build deep AI engineering understanding while accelerating product development.

**Understand → Design → AI-assisted implementation → Review → Evaluate.**

- For unfamiliar AI concepts, start with the theory, a small educational experiment, and a discussion of how the mechanism fits the system. The developer should be able to explain the design, trade-offs, and failure modes before relying on it.
- For concepts the developer understands, use Codex to accelerate implementation. Delegate familiar engineering work such as parsing, tree traversal, boilerplate, testing, benchmarking, and routine refactoring. Use mature libraries where they fit, and add abstractions when they solve a concrete problem.
- Review the design and implementation together. Preserve experimental baselines, measure the effect of architectural changes, and record significant decisions, assumptions, limitations, and unresolved problems.
- Keep course exercises in their separate repository and small learning experiments in `experiments/`. Use `tests/` for automated tests and `docs/` for decisions, learning progress, and evaluation reports. Start with synthetic conflicts in disposable Git repositories.

### Daily time budget through December 25

| Time | Focus |
| --- | --- |
| 1 hour | Course and new theory |
| 30 minutes | Knowledge verification and architecture |
| 3 hours | Development and integration |
| 1.5 hours | Experimentation and evaluation |
| **6 hours** | **Daily total** |

Treat the allocations as flexible. Judge progress by what the developer understands, what the product can do, and the quality of the engineering. Discuss changes to the daily learning roadmap with the developer.

## Roadmap

Use the [learning log](learning_log.md) and [evaluation archive](evaluations/) as the record of completed experiments. Integrate and evaluate incrementally through December 25.

| Phase | Focus |
| --- | --- |
| Preserve baselines | Retain the existing three-way conflict fixtures, structured responses, and two-pass retrieval traces. Establish reproducible cases for compatible branch changes, ambiguous intent, and missing repository context. |
| Integrate hybrid retrieval | Combine structural, lexical, and semantic retrieval. Compare the evidence returned by each approach and by hybrid retrieval on the same conflicts. |
| Investigate with tools | Let the model inspect repository evidence iteratively. Budget context and tokens, bound tool calls, and make the stopping reason visible. |
| Verify and review | Run applicable syntax and behavior checks in isolation. Show the diff, ambiguity or missing evidence, and verification results. Apply a proposal only after explicit developer approval. |
| Evaluate and demonstrate | Compare the integrated workflow with the preserved baselines using the same fixtures. Report resolution correctness, preservation of branch behavior, handling of ambiguity and missing context, latency, token use, and inference cost. Save fixtures, run instructions, settings, and observed failures. Repeat model runs where practical and report variation. Demonstrate conflict discovery through verified, developer-approved application in a disposable repository. |
| Begin desktop work if time permits | Start a minimal desktop workflow for reviewing conflicts and proposals if there is time alongside the core milestone work. |

After December 25, continue toward the complete desktop client with standard Git operations, broader repository understanding and conflict coverage, automated verification, and safe recovery. Use evaluation results to guide further model and architecture work.

## Day 1 progress · December 14, 2026

Completed Day 1 of Ed Donner’s *AI Engineer Core Track — LLM Engineering, RAG, QLoRA, Agents*. Topics included local versus hosted LLMs, training versus inference, tokens and context windows, system and user messages, probabilistic generation, and temperature.

The uv project is initialized, the OpenAI SDK is a dependency, and the first experiment has a file at [`experiments/basic_merge/merge_experiment.py`](../experiments/basic_merge/merge_experiment.py).

The developer will implement the first API call independently. The synthetic case has three versions of a Python function that calculates a total price. The base calculates the total, ours adds a discount, and theirs adds a delivery fee. Later prompt comparisons will check whether the proposal preserves both changes, maintains compatibility, and identifies any ambiguity, such as whether the discount should also apply to the delivery fee.

## Day 4 progress · December 17, 2026

Repository retrieval now combines literal Git grep for tracked text with an in-memory symbol index. Python AST and C# Tree-sitter extract definitions into the same path-and-source index, with one read and parse per tracked source file during construction. The resolution batch reuses that index. The router sends typed `definition` requests to the index and `text_search` requests to Git grep. It supplies evidence to at most one follow-up analysis when the initial result is `insufficient_context`.

The index achieved a **79.6× speedup** over repeated AST scans for 100 queries across **1,000 synthetic Python files**, including construction. Median wall time dropped from **8.45 s** to **106.15 ms** across five warm-cache trials. The archived benchmark records the 10-, 100-, and 1,000-file corpora, correctness checks, and peak Python allocations. [Benchmark results](evaluations/symbol-index-benchmark.json)

Natural-language instructions in the original retrieval queries missed literal text matches. With clearer query-field instructions and conflict-file exclusion, the live `gpt-6-luna` end-to-end evaluation passed **6/6** retrieval scenarios. The fresh regression passed **8/8** after assertion review. The evaluations retain exact checks for requested helper definitions and the proposed color behaviors, and permit different wording in explanations. [End-to-end responses](evaluations/retrieval-router-end-to-end-literal-queries.json) · [Final regression](evaluations/2026-12-17-day-4-regression.json) · [Day 4 learning log](learning_log.md)

The current system retrieves supporting evidence from the working tree and limits structural indexing to Python and C# declarations. Its fixed two-pass flow can leave additional context requests or choices for the developer. Generated proposals still need runtime verification. The small synthetic dataset provides an initial record of observed behavior, with real-repository coverage and repeatability still to evaluate.
