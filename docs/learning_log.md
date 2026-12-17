# Learning log

## Day 1 · December 14, 2026

### Progress

- Completed Day 1 of Ed Donner’s *AI Engineer Core Track — LLM Engineering, RAG, QLoRA, Agents*. The uv project and OpenAI SDK were in place for the first experiment.
- Implemented the first Python call that sends a synthetic three-way conflict to an LLM and returns a proposed merge. Started with a mocked test of the request and response, then switched to live cases that check the proposed code against expected results.
- Compared the original prompt with one that explicitly requested a three-way merge and called out same-line conflicts. Captured the full replies side by side. Kept the original function after the comparison and removed the alternate function and its test coverage.
- Clarified the long-term goal of a complete Git desktop client and the initial milestone of a Python CLI for AI-assisted conflict resolution. See the [product vision](product.md) and [project context](project_context.md).

### Concepts learned

- **LLM inference.** Covered local and hosted models, training and inference, tokens and context windows, probabilistic generation, and how temperature affects sampling. The experiment used hosted inference and left sampling settings at their defaults.
- **Prompt construction.** System and user messages carry the merge instructions and the labeled code inputs. Giving the model the common `base` lets it reason about what changed independently in `ours` and `theirs`.
- **Three-way merges.** Two edits to the same line can preserve compatible intent, as with the username length and character rules. Some changes require a developer decision, such as two branches giving the same positional argument different meanings.
- **Evaluation.** A mocked SDK response verifies the request and response path. A live case with an expected answer measures how a specific model response compares with that expectation. Parsing and formatting the Python consistently makes the comparison insensitive to layout and Markdown fences.

### Implementation details

- [`merge_code(base, ours, theirs)`](../experiments/01_basic_merge/merge_experiment.py) sends the three labeled snippets through OpenAI Chat Completions with `gpt-6-luna` and returns `response.choices[0].message.content`. The script loads the local `.env` with `python-dotenv` and passes the `OPENAI_API_KEY_DEV` environment variable to the SDK.
- The [live test suite](../tests/test_merge_experiment.py) defines each case with `base`, `ours`, `theirs`, and the expected merged code. It extracts a Markdown code block when present, normalizes the proposed and expected Python with `ast.parse` and `ast.unparse`, and compares the results. The proposed code is parsed for comparison and kept as text for review.

Run the current suite with the configured OpenAI credential and network access. It makes one API call per case.

```sh
uv run python -m unittest discover -s tests -v
```

### Evaluation results

| Case | Expected result | Original prompt | Explicit three-way prompt |
| --- | --- | --- | --- |
| Discount and delivery fee | Apply the discount to the subtotal and add the fee. | Pass | Pass |
| Profile field cleanup | Strip whitespace from the name and title-case the city. | Pass | Pass |
| Username validation | Require 3–20 characters and alphanumeric text. | Pass | Pass |
| **Total** | | **3/3** | **3/3** |

Both prompts passed the paired live comparison. A fresh capture also produced identical raw replies for each pair. The original function passed all three cases again after the alternate prompt was removed. These runs show a tie on this fixture set.

### Known limitations

- The three fixtures are small, synthetic Python examples with compatible branch changes. Ambiguous intent, incompatible signatures, and repository-wide dependencies remain untested.
- Structural equality can reject a behaviorally equivalent rewrite. This test measures agreement with the expected code, and runtime correctness and compatibility require their own checks.
- The experiment supplies code strings directly and returns raw proposal text. Git conflict extraction, structured explanations, validation, and applying approved changes are later work.
- The comparison used one response per prompt per case in each run. Broader repeatability, latency, and inference cost remain unmeasured.

### Proposed next steps

1. Add a price conflict in which one branch uses the third positional argument for a discount and the other uses it for a delivery fee. Define success as explaining the ambiguity and presenting alternatives for the developer to choose from.
2. For the next prompt comparison, keep the inputs and model settings consistent, save the full replies, and repeat the cases to see how often each prompt preserves both changes and flags ambiguity.
3. Create a conflict in a disposable Git repository and inspect its `base`, `ours`, and `theirs` index entries to connect the synthetic experiment to Git’s representation of a real merge.

## Day 2 · December 15, 2026

### Progress and implementation

- The [Git integration experiment](../experiments/git_integration/git_experiment.py) finds unmerged paths with `git diff --name-only --diff-filter=U` and reads `base`, `ours`, and `theirs` from the index with `git show :1:<path>`, `:2:<path>`, and `:3:<path>`.
- The [AI Git merge experiment](../experiments/ai_git_merge/ai_git_merge_experiment.py) connects those Git helpers to the model. It reads each conflicting file from the configured playground repository, passes its three versions to `analyze_conflict()`, and prints the status, explanation, merged code, and options for inspection.
- [`analyze_conflict(client, model, base, ours, theirs)`](../experiments/basic_merge/merge_experiment.py) takes the client and model from its caller. It uses `client.chat.completions.parse()` with `response_format=ConflictAnalysis` and returns the parsed Pydantic response.
- The [live evaluation](../tests/test_merge_experiment.py) retains the discount and delivery fee, profile cleanup, and username validation baselines. It adds a text-color decision and a normalize/standardize case where helper contracts are missing.

### Concepts learned

- **Git’s unmerged index.** Stage 1 stores the common ancestor, stage 2 stores our version, and stage 3 stores their version. Reading these entries gives the model three distinct inputs for comparing each branch against the base.
- **Structured outputs.** Pydantic validates the allowed status values and field types. The prompt specifies the field requirements for each status, and the evaluation checks whether the model follows those requirements and preserves the expected code constructs.
- **Missing context and developer intent.** Blue and red are both concrete color choices, so the developer must decide between them. Combining `normalize(values, clamp=True)` with `standardize(values)` requires technical evidence about the helper APIs before we can decide which resolutions are valid.
- **Controlled comparisons.** Reusing the same fixtures and assertions let us observe the effect of changing the model and then refining the prompt. The model swap produced the same failure. Both models passed that case after the prompt revision.

### ConflictAnalysis schema

`ConflictAnalysis` contains a `status` drawn from the three values below, an `explanation` string, `merged_code` as a string or `null`, and `options` as a list of `MergeOption` objects. Each option has a `description` string and a `code` string.

| Status | Explanation | `merged_code` | `options` |
| --- | --- | --- | --- |
| `resolvable` | Describe how the compatible changes were combined. | Proposed Python code | `[]` |
| `ambiguous` | Explain the choice the developer needs to make. | `null` | Meaningful alternatives with descriptions and code |
| `insufficient_context` | Identify the technical information needed for a reliable resolution. | `null` | `[]` |

### Model comparison and prompt refinement

In the initial full-suite runs, both models passed the three resolvable baselines and the ambiguous text-color case. Both failed normalize/standardize by returning `ambiguous` after identifying the missing helper contracts. Both left `merged_code` unset. Luna offered two options and Astra offered three.

The revised prompt asks the model to compare both branches with the base and check for missing technical context before offering alternatives. If a missing definition, interface, or dependency could determine compatibility, the model should return `insufficient_context` and ask for that evidence. The prompt also specifies when to populate `merged_code` and `options`.

| Model | Initial prompt | Revised prompt |
| --- | ---: | ---: |
| `gpt-6-luna` | 4/5 | **5/5** |
| `gpt-6.3-astra` | 4/5 | **5/5** |

Both revised runs returned `insufficient_context`, `merged_code: null`, and `options: []` for normalize/standardize. They requested evidence about the helper behavior and whether `standardize()` accepts or provides equivalent clamping. Both models still classified text color as `ambiguous` and offered blue and red options. All three resolvable baselines passed their static code checks. [Full evaluation report](structured_output_evaluation.md)

### Evaluation limitations and repository context

- Each full run used five small synthetic Python fixtures and one response per case per model. These results describe the observed replies. They leave repeatability, real repository conflicts, and cross-file changes unmeasured.
- The evaluation checks status, field contents, and selected Python AST expressions. It inspects generated code as data. Passing these checks gives evidence that expected constructs are present, while runtime behavior and compatibility require separate verification.
- The evaluation supplies three snippets directly. It exercises model behavior independently of the Git integration and shows what happens when a conflict depends on code outside those snippets.

Normalize/standardize shows why repository context retrieval is needed. The three versions tell us that one branch added clamping and the other switched helpers. A safe proposal also needs the helpers’ definitions and signatures, relevant call sites, and any tests or documentation that establish their behavior. Retrieving the relevant files from the appropriate Git revisions would give the model evidence to assess compatibility and give the developer sources to inspect. If the evidence is still missing, the result should stay `insufficient_context`. A future evaluation can run the same conflict with and without that retrieved context to see whether the added evidence supports a verifiable resolution.

### Evaluation archive

The [response archive](evaluations/2026-12-15-structured-merge-responses.json) contains all ten revised-prompt responses with their test outcomes, plus both complete normalize/standardize replies from the separate initial-prompt reruns. The report records the scores from the original full-suite runs. The archived initial-prompt replies come from the follow-up requests.

## Day 3 · December 16, 2026

### Context engineering and controlled experiments

Context engineering gives the model the evidence it needs for a decision. In a three-way merge, `base`, `ours`, and `theirs` show what changed. Definitions from elsewhere in the repository can establish what a call does, which arguments it accepts, and whether two branch changes can work together. Some decisions still require the developer to clarify the intended behavior.

The controlled experiment held the model (`gpt-6-luna`), system prompt, three conflict versions, and response schema constant. The base called `normalize(values)`, ours added `clamp=True`, and theirs switched to `standardize(values)`. The supplied helpers divide each value by 100 for normalization and compute `(v - 50) / 10` for standardization. When supported and enabled, clamping limits the transformed values to `[-1, 1]`. [Context experiment](../experiments/context_engineering/context_experiment.py)

| Scenario | Context supplied | Observed result |
| --- | --- | --- |
| A · No context | `None`, which omits the context section. | `insufficient_context`. The model asked for the helper definitions. |
| B · Compatible context | Both definitions accept `clamp`, which defaults to `False`. | `resolvable`. The model proposed `standardize(values, clamp=True)`. |
| C · Potentially incompatible context | The same transformations, with clamping support removed from `standardize`. | `ambiguous`. The model offered one option per branch. Its explanation used “scales each value by 100” to describe a division. |

The complete replies and the exact supplied inputs are recorded together. [Controlled experiment results](../experiments/context_engineering/context_experiment_results.json)

### Structured context requests

`ConflictAnalysis.required_context` is a list of `ContextRequest` objects, each with a `symbol` and a `reason`. An `insufficient_context` response can identify the specific evidence to retrieve. `resolvable` and `ambiguous` responses are expected to leave the list empty. [Response models](../experiments/basic_merge/models.py)

The live `gpt-6-luna` evaluation passed **8/8 cases** after this field was added. The five existing cases and the three context scenarios retained their earlier classifications. The two no-context normalize/standardize cases requested exactly `normalize` and `standardize`, with reasons tied to the transformation and clamping behavior. Every resolvable or ambiguous reply had an empty list, including scenarios B and C. C added a third conditional option that standardizes first and then clamps the values explicitly if bounded output is intended. [All eight structured responses](evaluations/2026-12-16-required-context-responses.json)

### Python AST parsing and symbol retrieval

The repository search walks Python files and uses `ast.parse()` to identify synchronous functions, asynchronous functions, and classes by name. AST line positions recover each definition’s original source, including decorators. The context sent to the model lists each matching definition under its repository-relative file path and requested symbol. The search skips unreadable or unparseable files and treats the source as data. [Symbol search](../experiments/repository_inspection/symbol_search.py)

Bare requests such as `normalize` can return definitions from multiple files. Module-qualified requests such as `transforms.normalize` narrow the search to matching module paths, which keeps an unrelated `normalize` definition out of the result. Requests that consist of prose fall outside this identifier-based lookup.

### Two-pass resolution and Git experiment

`analyze_conflict()` handles one model call using the shared Pydantic models. `resolve_conflict()` coordinates repository lookup and the possible follow-up. [Resolution pipeline](../experiments/resolution_pipeline.py)

1. Analyze the three Git versions without additional context and return the SDK-parsed `ConflictAnalysis`.
2. If the initial status is `insufficient_context`, look up the requested symbols. Empty requests or an empty search result end the run after the first call.
3. When the lookup returns definitions, make one follow-up call with those definitions and the original conflict versions. Return the resulting analysis for inspection.

The end-to-end experiment created a real conflict in `prepare_values.py` inside a disposable Git repository. Both helper definitions lived in `transforms.py` and supported clamping. The first live run requested `transforms.normalize` and `transforms.standardize`. The bare-name lookup found neither definition, so the initial `insufficient_context` analysis was the final result for that run.

After adding module-qualified lookup, the experiment retrieved both definitions and made the second call. Luna unexpectedly returned `ambiguous`, with two options that each kept one branch. The helper signatures support the combined call from scenario B. In this run Luna considered the caller’s intended transformation unresolved. The experiment logged the initial analysis, requested symbols, retrieved source, and final analysis without applying or running a proposal. [Git experiment](../experiments/context_engineering/resolution_pipeline_experiment.py) · [Both live traces](evaluations/2026-12-16-two-pass-resolution-traces.txt)

### Edge-case tests and limitations

All **eight offline pipeline tests** passed. They covered the following behavior. [Pipeline tests](../tests/test_resolution_pipeline.py)

- `analyze_conflict()` returns the SDK’s parsed object and raises a clear error when the parsed response is missing.
- Retrieval collects multiple definitions, including decorated and asynchronous functions. Qualified lookup selects the matching module even when another file contains a same-named function.
- Empty requests and missing symbols prevent a retry. `resolvable` and `ambiguous` statuses skip retrieval even when the mocked response includes a spurious request.
- Partial retrieval permits one follow-up call. The Git-backed test verified that both definitions passed to the follow-up call and that the file remained unmerged. The existing eight evaluation cases also passed when replayed offline from their archived responses.

The lookup is a Python definition scan of the working tree. It can return several matches for a bare name, and module-path matching only approximates Python import resolution. Retrieval of call sites, documentation, and definitions from specific Git revisions remains outside this scan. The two-pass design can hand back another `insufficient_context` result if the first retrieval supplies only part of the evidence.

The evaluation uses small synthetic fixtures and one live response per case. Its assertions check response fields and selected AST constructs. Runtime behavior, repeatability, repository-scale retrieval, and the cause of the different classifications in scenario B and the Git experiment remain open questions.

## Day 4 · December 17, 2026

### Lexical and structural retrieval

- `git grep` searches tracked working-tree files for literal text. Matching file paths, line numbers, and a configurable context window make identifiers, callers, configuration, and documentation inspectable across file types. The playground test showed the same `normalize` hits with 0, 3, and 5 lines of context, five `clamp` hits, and a hit in tracked Markdown. A clean miss returned an empty string. Git diagnostics from an unreadable file surfaced even when Git returned matches elsewhere. [Search transcript](evaluations/2026-12-17-git-grep-search-outputs.txt)
- The symbol index reads and parses each unique tracked source file once per build. Python AST extraction records functions and classes with their original definitions. Tree-sitter records C# class and method declarations, including nested classes and overloads. The index retains duplicate matches with their file paths and supports qualified Python module and C# type names. The repeated Python AST scan remains an experimental baseline. [Index implementation](../experiments/repository_inspection/symbol_index.py)

### Index benchmark

Five warm-cache trials compared repeated scans with an in-memory index on the same tracked Python files and query workloads. Both approaches returned identical paths and source snippets for the tested unique symbols, duplicate names, and missing names. Indexed totals include construction in every trial. [Benchmark runner](../experiments/repository_inspection/benchmark_symbol_index.py) · [Raw results](evaluations/symbol-index-benchmark.json)

| Synthetic Python files | Median build | Median scan time for 100 queries | Median index time for build and 100 queries | Speedup |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 12.54 ms | 130.17 ms | 12.54 ms | 10.4× |
| 100 | 23.14 ms | 1.01 s | 23.15 ms | 43.8× |
| 1,000 | 106.14 ms | 8.45 s | 106.15 ms | **79.6×** |

Indexing paid off for repeated queries in these runs. A single lookup cost less with a scan once index construction was included. The timing covers local retrieval. Peak memory figures in the archive measure Python allocations separately from timing.

### Retrieval router and live evaluation

`ContextRequest` now carries `type`, `query`, and `reason`. The router sends `definition` requests to a shared repository index and `text_search` requests to literal Git grep. The pipeline first analyzes the three Git versions, then retrieves context for `insufficient_context` requests. It makes one follow-up call when retrieval returns evidence. The current conflict file is excluded from that retrieval because its three versions are already part of the prompt. [Router](../experiments/repository_inspection/retrieval_router.py) · [Pipeline](../experiments/resolution_pipeline.py)

In the initial live run, three text-dependent scenarios missed expected evidence because Luna put natural-language search instructions in `query`. Git grep looked for those sentences verbatim. The response schema clarified that `query` holds one exact symbol or literal search phrase and that `reason` carries the explanation. With that guidance and conflict-file exclusion, the end-to-end run passed **6/6** scenarios. Python definitions, C# methods, docs, caller references, and mixed requests all retrieved the expected evidence. The caller case stayed `ambiguous`, and the unmatched case stopped after one call. [Initial run](evaluations/retrieval-router-end-to-end.json) · [Passing run](evaluations/retrieval-router-end-to-end-literal-queries.json)

### Regression assertion review

The initial regression run recorded **6/8**. One explanation described the color conflict without naming the colors, and a technically relevant request used the American spelling `behavior`, which the original `behavio[u]r` pattern excluded. The tests now require blue and red to be returned by the proposed `text_color()` implementations and use structured definition requests to verify the missing helpers. Explanations still need content. Request reasons must remain relevant and may use either `behavior` or `behaviour`.

Both archived regression runs replayed **8/8** with the reviewed assertions. Negative checks confirmed that irrelevant reasons, wrong symbols, and a correct color returned only by an unrelated function still fail. All **16 offline tests** passed, and the fresh live regression also passed **8/8**. [Initial regression responses](evaluations/retrieval-router-regression.json) · [Passing router regression](evaluations/retrieval-router-regression-literal-queries.json) · [Final Day 4 regression](evaluations/2026-12-17-day-4-regression.json)

### Remaining limitations

- Retrieval reads the working tree. The three conflict versions come from Git’s index stages, and supporting definitions and text still come from the checked-out files. A symbol that exists only in another revision can be missed.
- Structural extraction currently covers Python functions and classes and C# classes and methods. Lexical search reaches other tracked text, with literal matching and limited ability to infer which references establish a contract.
- Orchestration is fixed at two inference calls. A second analysis can request more evidence or stay ambiguous, leaving that decision for the developer.
- Evaluations inspect structured responses and selected source constructs. Generated proposals remain unverified at runtime. The small synthetic dataset and single live responses per case in each run leave repeatability and real-repository coverage open.
