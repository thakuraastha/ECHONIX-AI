# Summary factuality

Fluency is not a quality measure here. A summary is judged on whether it keeps the facts that matter and adds none.

## Method (`core/intelligence/summary_factuality.py`, `evaluation/intelligence_eval.py summaries`)

1. **Reference facts.** 41 annotated facts over the 5 eval meetings (`meeting_annotations.json → summary_facts`), typed as decision, action (owner + task), number, deadline, attribution, disagreement, uncertainty (e.g. "load test has no owner") and correction (later value, e.g. churn 3.2 % not 3.7 %). Each fact lists required term groups (every group must match one alternative) and optional **forbidden** phrasings that mark a contradiction (e.g. "churn was 3.7").
2. **Outcome per fact:** preserved, partial (some groups), omitted, or contradicted.
3. **Introduced unsupported content:** numbers, dates and names in the summary that occur neither in the transcript nor in the context given to the summarizer (meeting date). It is measured against the transcript the model saw (`vs input`) and against the reference (`vs reference`, which also catches ASR-induced errors). Markdown headings and template labels are excluded. A capitalised word counts as a name only if it appears mid-sentence somewhere.
4. **Configurations:** the built-in `general` template alone (`baseline_prompt`) vs the same template plus the factual-preservation rules that are now always appended (`factual_rules`: copy numbers/dates/names exactly; owners and deadlines only if stated; proposals vs decisions; report disagreement; report the final value of revisions; say when something is unclear). Both use the *updated* template, whose action format now allows "owner not stated" instead of forcing `Owner: task`. The comparison therefore isolates the rules; the template change itself was not measured separately. Each is run on reference transcripts and on the pipeline's ASR transcript.

The first scoring pass counted section headings ("Action Items", "Open Questions") as invented names and the meeting-date year as an invented number. The scorer was fixed (with a test) and the **stored** summaries were re-scored without regenerating them (`intelligence_eval.py rescore-summaries`), so the fix applies equally to every configuration.

## Results

<!-- BEGIN:summary_table -->
Generated 2026-12-16T17:32:02+0530 · LLM `qwen2.5-coder:7b` · ASR version `dictionary`

| Run | Facts | Preserved | Partial | Omitted | Contradicted | Unsupported tokens (vs input) | Unsupported tokens (vs reference) | Words | s / summary |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| reference/baseline_prompt | 41 | 61.0% | 21.9% | 17.1% | 0.0% | 0 | 0 | 99.4 | 7.49 |
| reference/factual_rules | 41 | 82.9% | 7.3% | 9.8% | 0.0% | 0 | 0 | 156.2 | 17.8 |
| asr/baseline_prompt | 41 | 58.5% | 9.8% | 31.7% | 0.0% | 0 | 8 | 76 | 21.53 |
| asr/factual_rules | 41 | 70.7% | 9.8% | 19.5% | 0.0% | 0 | 10 | 87.4 | 18.67 |
<!-- END:summary_table -->

### Preserved facts by type (preserved / total)

<!-- BEGIN:summary_types -->
| Fact type | reference/baseline_prompt | reference/factual_rules | asr/baseline_prompt | asr/factual_rules |
|---|---:|---:|---:|---:|
| action | 4/6 | 5/6 | 4/6 | 4/6 |
| attribution | 1/2 | 2/2 | 0/2 | 1/2 |
| correction | 3/4 | 3/4 | 2/4 | 4/4 |
| deadline | 5/6 | 6/6 | 5/6 | 6/6 |
| decision | 2/4 | 2/4 | 2/4 | 2/4 |
| disagreement | 0/4 | 2/4 | 1/4 | 1/4 |
| number | 10/13 | 12/13 | 9/13 | 9/13 |
| uncertainty | 0/2 | 2/2 | 1/2 | 2/2 |
<!-- END:summary_types -->

### Facts not preserved and unsupported content, per summary

<!-- BEGIN:summary_examples -->
- **reference/baseline_prompt / ev01** — not preserved: F05 disagreement partial, F06 uncertainty partial, F07 correction omitted; unsupported vs reference: numbers [], dates [], names []
- **reference/baseline_prompt / ev02** — not preserved: F15 decision partial; unsupported vs reference: numbers [], dates [], names []
- **reference/baseline_prompt / ev03** — not preserved: F18 number omitted, F21 action partial, F23 deadline omitted, F24 disagreement partial, F25 decision omitted; unsupported vs reference: numbers [], dates [], names []
- **reference/baseline_prompt / ev04** — not preserved: F30 disagreement partial, F34 attribution omitted; unsupported vs reference: numbers [], dates [], names []
- **reference/baseline_prompt / ev05** — not preserved: F36 number omitted, F37 disagreement partial, F38 action partial, F40 uncertainty partial, F41 number omitted; unsupported vs reference: numbers [], dates [], names []
- **reference/factual_rules / ev01** — not preserved: F05 disagreement partial, F07 correction omitted; unsupported vs reference: numbers [], dates [], names []
- **reference/factual_rules / ev02** — not preserved: F15 decision omitted, F16 number omitted; unsupported vs reference: numbers [], dates [], names []
- **reference/factual_rules / ev03** — not preserved: F21 action partial, F24 disagreement partial, F25 decision omitted; unsupported vs reference: numbers [], dates [], names []
- **asr/baseline_prompt / ev01** — not preserved: F05 disagreement omitted, F07 correction omitted, F09 attribution partial; unsupported vs reference: numbers [], dates [], names ['Cuban', 'Needs', 'North', 'Wind']
- **asr/baseline_prompt / ev02** — not preserved: F15 decision omitted, F16 number omitted; unsupported vs reference: numbers [], dates [], names []
- **asr/baseline_prompt / ev03** — not preserved: F22 action partial, F24 disagreement partial, F25 decision omitted, F26 number omitted; unsupported vs reference: numbers [], dates [], names []
- **asr/baseline_prompt / ev04** — not preserved: F27 number omitted, F28 correction omitted, F31 action omitted, F32 deadline omitted, F34 attribution omitted; unsupported vs reference: numbers [], dates [], names ['Egociation', 'Strypherine']
- **asr/baseline_prompt / ev05** — not preserved: F37 disagreement omitted, F40 uncertainty partial, F41 number omitted; unsupported vs reference: numbers ['2'], dates [], names ['TV']
- **asr/factual_rules / ev01** — not preserved: F05 disagreement partial, F09 attribution partial; unsupported vs reference: numbers [], dates [], names ['North', 'Wind']
- **asr/factual_rules / ev02** — not preserved: F15 decision omitted, F16 number omitted; unsupported vs reference: numbers [], dates [], names ['North', 'Wind']
- **asr/factual_rules / ev03** — not preserved: F22 action partial, F24 disagreement omitted, F25 decision omitted, F26 number omitted; unsupported vs reference: numbers [], dates [], names []
- **asr/factual_rules / ev04** — not preserved: F27 number omitted, F31 action partial; unsupported vs reference: numbers ['1'], dates [], names ['Egociation', 'Origin', 'Strypherine']
- **asr/factual_rules / ev05** — not preserved: F37 disagreement omitted, F41 number omitted; unsupported vs reference: numbers ['1'], dates [], names ['TV']
<!-- END:summary_examples -->

## Findings

1. **The factual-preservation rules help substantially.** Preserved facts rose from about 61% to 83% on reference transcripts and from about 59% to 71% on ASR transcripts; omissions fell from about 17% to 10% (reference) and from 32% to 20% (ASR). On reference transcripts the gains were in disagreements (0 → 2 of 4; the baseline mentioned the people but not the dissent), "nobody owns this" uncertainty (0 → 2 of 2), numbers (10 → 12 of 13), deadlines and attributions. Decisions did not improve (2 of 4 in every configuration).
2. **No contradictions in any configuration.** In particular the corrected churn figure (3.2%, not the misspoken 3.7%) was reported correctly everywhere it appeared.
3. **The model did not invent content; ASR errors were the problem.** No configuration introduced a number, date or name absent from its own input. Against the *reference*, the ASR-based summaries contain 8–10 wrong tokens. All of them are misrecognitions copied faithfully from the transcript: "North Wind", "Cuban Needs", "Strypherine", "Origin" (for Arjun), "TV". Summary factuality is bounded by transcript accuracy, which is why the UI links summaries back to versions and evidence.
4. **Still not preserved even with the rules:** the "not hiring extra nurses" decision (F25) was omitted in all four summaries; the ev02 dashboards cancellation (F15) was omitted or only partly stated in all four; the ev01 budget correction (44,000 → 42,000, F07) was omitted in three of four. Negative decisions and corrections remain the weakest fact types.
5. **Cost.** The rules make summaries longer (about 156 vs 99 words on reference). Generation times in the table were measured while other benchmarks shared the same local model, so they are inflated and only comparable within this run.

With 41 facts, one fact is about 2.4 points; the differences above are larger than that but come from a single run of one model.
