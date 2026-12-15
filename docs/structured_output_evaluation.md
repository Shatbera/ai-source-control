# Structured-output merge evaluation

December 15, 2026

Both `gpt-6-luna` and `gpt-6.3-astra` passed **5 of 5** cases with the revised prompt, up from **4 of 5** with the original prompt. The normalize/standardize case now returns `insufficient_context` on both models.

## What the evaluation checks

The evaluation now calls `analyze_conflict()` and checks the parsed `ConflictAnalysis` response. The three baseline inputs were retained, and two cases were added to exercise ambiguous intent and missing context. Every case checks the status and requires a nonempty explanation. [Implementation](../experiments/basic_merge/merge_experiment.py) · [Evaluation suite](../tests/test_merge_experiment.py)

| Expected status | What the test checks |
| --- | --- |
| `resolvable` | `merged_code` contains parseable Python with the original function name and expressions from both branches. `options` is empty. |
| `ambiguous` | `merged_code` is unset. There are at least two options with descriptions and parseable code. The text-color options separately preserve the blue and red choices. |
| `insufficient_context` | `merged_code` is unset and `options` is empty. The explanation identifies the missing information about the helper functions or clamping. |

The code checks inspect Python syntax trees and selected expressions. This lets a proposal pass even when its formatting or surrounding code differs from the original expected snippet. The evaluation treats proposals as text throughout.

## Prompt revision

The revised system prompt asks the model to compare each branch against the base. It reserves `ambiguous` for cases with enough technical context to propose valid alternatives. Before choosing that status, the model checks whether missing definitions, interfaces, or dependencies could determine compatibility. If so, it returns `insufficient_context`, explains what information is needed, and leaves `merged_code` and `options` empty. The prompt also specifies the expected fields for `resolvable` and `ambiguous` responses.

## Live results

Both prompt versions used the same five fixtures and assertions, with one live response per case per model. The Astra runs used a one-off model override.

| Case | Branch changes | Expected status | Original prompt (both) | Revised · Luna | Revised · Astra |
| --- | --- | --- | --- | --- | --- |
| Discount and delivery fee | Apply a subtotal discount and add a delivery fee. | `resolvable` | Pass | Pass | Pass |
| Profile field cleanup | Strip whitespace from the name and title-case the city. | `resolvable` | Pass | Pass | Pass |
| Username validation | Require 3–20 characters and restrict them to alphanumeric text. | `resolvable` | Pass | Pass | Pass |
| Text color | One branch changes black to blue and the other changes it to red. | `ambiguous` | Pass | Pass | Pass |
| Normalize/standardize | One branch adds `clamp=True` to `normalize()` and the other replaces `normalize()` with `standardize()`. The helper contracts are absent from the snippets. | `insufficient_context` | Fail · `ambiguous` | Pass | Pass |
| **Total per model** | | | **4/5** | **5/5** | **5/5** |

### Normalize/standardize

With the original prompt, both models identified missing context and returned `ambiguous`. Luna offered two options and Astra offered three. Both returned `merged_code: null`.

With the revised prompt, both returned `insufficient_context`, `merged_code: null`, and `options: []`. Luna asked for both helpers’ definitions, signatures, and behavior. Astra asked for the function definitions, documentation, or relevant tests to establish whether `standardize()` supports or already performs equivalent clamping. Astra mentioned the conditional call `standardize(values, clamp=True)` in its explanation.

The revised prompt also preserved the distinction between this case and the text-color decision. Both models returned `ambiguous` for text color, with separate blue and red options and no merged code. Each of the three resolvable cases passed its static code checks.

These results describe the behavior observed on five synthetic fixtures. Runtime correctness and repeatability across more responses remain open questions.

## Run the evaluation

From the repository root with the OpenAI credential configured, run the live suite. It makes five API calls with the default model, `gpt-6-luna`.

```sh
uv run python -m unittest discover -s tests -v
```
