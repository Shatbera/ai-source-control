# AI Source Control

## Problem

Traditional source control tools rely primarily on textual and structural merging algorithms. When automatic merging fails, developers must manually inspect conflicting code and decide how to combine changes.

This process can be time-consuming, difficult to understand and prone to accidentally discarding important functionality.

## Product vision

Build a complete, intelligent Git desktop client that makes source control simpler, safer and more intuitive through AI-powered code understanding.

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

## Initial MVP

A Python command-line merge engine built on top of Git, capable of:

- Detecting unresolved merge conflicts.
- Extracting base, ours and theirs.
- Analyzing conflicts using an LLM.
- Proposing merged code.
- Explaining the proposed resolution.
- Identifying ambiguous decisions.
- Presenting alternative resolutions.
- Requiring explicit developer approval before applying changes.

## Initial non-goals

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