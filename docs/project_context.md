# AI Source Control

## Product vision

**Merge your work confidently without accidentally losing important changes.**

The long-term goal is a complete Git desktop client for developers and teams. Git performs the standard merge first. When conflicts remain, AI analyzes what each branch changed, proposes a resolution that preserves compatible behavior, and explains ambiguous choices in terms of what the software should do. Developers can inspect the actual code changes, review validation results where available, and decide whether to apply the proposal.

The desktop client will support standard Git operations, repository-wide code understanding, semantic conflict detection, automated verification, and safe recovery. Success means reducing manual conflict resolution work while preserving compatible changes, surfacing ambiguity, and keeping developers in control. The project is both a practical AI engineering portfolio project and a potential commercial product. See [the full product vision](product.md).

## Initial scope

The first MVP is a Python CLI merge engine built on top of Git. It detects conflicts left unresolved by Git, extracts their base, ours, and theirs versions, and asks an LLM to propose merged code. The CLI shows the actual proposed changes for inspection, explains how they preserve compatible changes, and presents alternatives when developer intent is ambiguous. Applying any proposal requires explicit developer approval.

Start with synthetic conflicts in disposable Git repositories. Use Python, uv, the OpenAI Python SDK and API, Git, and VS Code. Automated validation and the desktop interface are later milestones. Keep the initial work focused on merge resolution and introduce frameworks or infrastructure when a concrete problem calls for them.

Keep course exercises in a separate repository and learning experiments in `experiments/`. Add `src/` for production code and `tests/` for automated tests as needed. Use `docs/` to record decisions and learning progress.

## Learning objectives

The project builds on professional C# and Unity experience and AI coursework. The current study rhythm allocates roughly two hours per day to structured learning and two hours to independent project work. Discuss any changes to the daily learning roadmap with the developer.

- Build production Python skills and learn how to use LLM APIs, reason about inference and context windows, design prompts, and validate structured outputs.
- Learn how Git represents three-way conflicts and use code analysis, including abstract syntax trees, to understand changes and dependencies.
- Use embeddings, semantic search, and retrieval-augmented generation to test which repository context improves merge proposals.
- Learn function and tool calling by implementing a basic agent loop before considering an orchestration framework. Explore automated verification and sandboxed execution as the project starts running proposed code.
- Build reproducible evaluations that compare correctness, preservation of branch behavior, latency, and inference cost.
- Develop production AI architecture and deployment skills. Consider PyTorch and fine-tuning if evaluations identify a problem they might address.

## Provisional roadmap

| Phase | Focus |
| --- | --- |
| 1. Basic experiments | Call an LLM from Python, simulate three-way conflicts, compare prompts, evaluate resolutions manually, and learn how Git represents conflicts. |
| 2. Basic merge engine | Extract real conflict versions from Git, introduce structured responses, display proposals, and build reproducible conflict cases. |
| 3. Context-aware resolution | Analyze nearby code and dependencies, then compare which retrieval strategies provide useful context. |
| 4. Intelligent merge agent | Add repository inspection tools and an agent loop. Validate proposals in isolation and look for lost behavior. |
| 5. Evaluation and optimization | Benchmark merge approaches and models for correctness, behavior preservation, cost, and latency. Explore specialized code models or fine-tuning if warranted. |
| 6. Product development | Improve the developer interface, recovery, reliability, and support for more complex workflows. |

## Day 1 progress · December 14, 2026

Completed Day 1 of Ed Donner’s *AI Engineer Core Track — LLM Engineering, RAG, QLoRA, Agents*. Topics included local versus hosted LLMs, training versus inference, tokens and context windows, system and user messages, probabilistic generation, and temperature.

The uv project is initialized, the OpenAI SDK is a dependency, and the first experiment has a file at [`experiments/01_basic_merge/merge_experiment.py`](../experiments/01_basic_merge/merge_experiment.py).

The developer will implement the first API call independently. The synthetic case has three versions of a Python function that calculates a total price. The base calculates the total, ours adds a discount, and theirs adds a delivery fee. Later prompt comparisons will check whether the proposal preserves both changes, maintains compatibility, and identifies any ambiguity, such as whether the discount should also apply to the delivery fee.
