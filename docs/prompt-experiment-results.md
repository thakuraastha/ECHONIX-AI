# Weekly Report Prompt Experiment Results

This report records the prompt and transcript-processing comparison used to select the recommended weekly-report configuration.

## Experiment setup

The experiment compared multiple model and preprocessing combinations against a fixed set of meeting transcripts. Each result was reviewed for:

- Speaker identification
- Action-item ownership
- Decision capture
- Missing information
- Fabricated information
- Output-format compliance

The comparison included raw transcripts and transcripts modified by a speaker-segmentation step.

## Key metrics

The strongest configuration was the raw transcript with the 5.3-chat model. It produced the lowest combined count of attribution, omission, and fabrication errors in the evaluated runs.

The speaker-segmentation tool did not improve this model's results. In several cases, segmentation removed conversational cues needed to infer identity and ownership.

The o4-mini configuration was not selected for this task because its observed attribution and completeness errors were higher on the evaluated sample.

## Core findings

### 1. Raw context preserved useful evidence

The best model used transitions, replies, domain terms, and nearby statements to infer who owned a task. Splitting the transcript too aggressively reduced that context.

### 2. Role descriptions alone were insufficient

The model performed better when each person had both a responsibility boundary and distinctive technical keywords. Arbitration rules were valuable when multiple members discussed the same system.

### 3. Formatting rules were reliable when explicit

Exact headings, table columns, and checkbox syntax were usually followed. Vague requests such as `write a weekly report` produced less consistent structure.

### 4. Smaller models needed stronger constraints

Shorter prompts were not always better. Models with weaker reasoning benefited from explicit ownership rules and a strict instruction not to invent missing details.

## Error categories

| Category | Definition | Typical mitigation |
| --- | --- | --- |
| Identity error | Statement assigned to the wrong person | Improve unique keywords and role boundaries |
| Ownership error | Action assigned to a participant rather than the responsible owner | Add arbitration rules |
| Omission | Important decision or action missing | Require evidence-based extraction before summarization |
| Fabrication | Output contains unsupported detail | Prohibit inference beyond transcript evidence |
| Format error | Missing heading, column, or checkbox | Provide an exact output skeleton |

## Decision

Use the raw transcript with the best-performing chat model and the two-layer role matrix:

1. Responsibility boundaries
2. Distinctive technical keywords

Do not enable speaker segmentation by default. Treat it as an optional experiment that must be validated against the same reference set.

## Follow-up actions

- Expand the evaluation set with more teams and meeting styles.
- Track error counts separately for identity, ownership, omissions, and fabrication.
- Re-run the benchmark when the model, transcription backend, or prompt changes.
- Keep a human-reviewed reference report for regression testing.

Related files:

- [Prompt Authoring Guide](prompt-authoring-guide.md)
- [Weekly Report Prompt](prompt.md)
