# AI Source Control

## Problem

Traditional source control tools rely primarily on textual and structural merging algorithms. When automatic merging fails, developers must manually inspect conflicting code and decide how to combine changes.

This process can be time-consuming, difficult to understand and prone to accidentally discarding important functionality.

## Product vision

Build a complete, production-quality desktop Git client comparable to GitHub Desktop or Fork, with deeply integrated AI. Repository-aware conflict resolution is the first differentiating feature.

Enable developers to resolve conflicts by making decisions about intended functionality rather than manually reconciling conflicting lines of code.

## Target users

Software developers and development teams using Git for version control.

## Core experience

1. Perform traditional Git merging.
2. Identify unresolved conflicts.
3. Offer AI-assisted conflict resolution.
4. Analyze changes introduced by both branches.
5. Propose resolutions that preserve compatible changes.
6. Explain ambiguous conflicts and present understandable alternatives.
7. Allow developers to inspect the actual code changes.
8. Validate proposed resolutions where possible.
9. Require developer approval before applying AI-generated changes.

## Product principles

- Intent over text.
- Safety over automation.
- Clarity over complexity.
- Human control.
- Preservation and recoverability of developer changes.
- Seamless integration into the source control workflow.

## Long-term scope

A complete Git desktop client supporting standard source control operations, intelligent conflict resolution, repository-wide code understanding, semantic conflict detection, automated verification and safe recovery.

## December 25, 2026 milestone

Deliver an intermediate, interactive demonstration of repository-aware conflict resolution through a Python CLI built on Git. The workflow retrieves structural, lexical, and semantic evidence, combines it through hybrid RAG, and uses tool calls to investigate a conflict within a context and token budget.

Developers can inspect a proposed diff, review the explanation and any alternatives, see automated verification results, and explicitly approve applying the resolution. The milestone calls for a modular architecture and reproducible evaluation. A minimal desktop interface and visual conflict review can begin if time permits without compromising correctness or evaluation quality. [Milestone scope and roadmap](project_context.md#december-25-2026-milestone)

## Scope exclusions for the milestone

- Reimplementing Git.
- Repository hosting.
- Replacing GitHub.
- Building the complete desktop interface.
- Fully autonomous merging.
- Supporting every programming language and conflict type.

## Success criteria

- Preserve compatible changes from both branches.
- Recognize ambiguity instead of silently discarding functionality.
- Reduce the manual effort required to resolve conflicts.
- Provide understandable and verifiable resolutions.
- Maintain developer trust and control.

All AI-generated resolutions must be treated as proposals rather than guaranteed-correct solutions.
