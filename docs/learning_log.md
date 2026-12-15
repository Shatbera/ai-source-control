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
