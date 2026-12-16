# Action-item and decision evaluation

## Model (`core/intelligence/actions.py`, table `action_items`)

| Field | Rule |
|---|---|
| `task`, `kind` | action or decision |
| `status` | `proposed`, `agreed`, `rejected`, `revised`, `cancelled` |
| `owner` + `owner_source` | `explicit_name` only if the name is in the evidence ("Grace, can you…" + "Yes, I will"); `speaker_label` if a first-person commitment comes from a diarized speaker (`SPEAKER_02`, never turned into a name); otherwise **null / not_established** |
| `deadline` | Only if its date tokens occur in the evidence; otherwise null |
| `recording_id`, `transcript_version`, `evidence_segment_ids`, `quote`, `speaker`, `start_time`, `end_time` | Exact transcript span; playable in the UI |
| `verification` | `verified` (quote and task supported by the cited segments), `partially_verified`, `unverified` (no real span: owner, deadline and agreement removed) |
| `history` | Every later status change, with its quote and segment, including changes from later meetings |
| `disagreement` | Objections that were raised, kept instead of being folded into consensus |
| `id` | Deterministic (recording + version + segments + task), so re-extraction updates rather than duplicates |

**Never-do rules, enforced in code:** a suggestion is not promoted to `agreed` without an acceptance cue that is on topic; an explicit "nobody owns it" blocks ownership and agreement; an owner or deadline that the evidence does not state is removed (with a note); cancellations, rejections and revisions apply to an item only when the later turn is about the same task.

**Extractors.** `rules` is deterministic and has no model. `llm` is the local LLM proposing JSON, which then passes through the same verifier. Cross-meeting tracking (`reconcile`) links items across chronologically ordered meetings and keeps the earlier state in `history`.

## Method

Gold annotations: `evaluation/datasets/meeting_annotations.json`. There are 14 items across the 5 eval meetings (10 actions, 4 decisions/proposals), with the explicitly established owner (or null), deadline terms (or null), the acceptable statuses and the evidence utterances, plus 2 cross-meeting revision cases (load test assigned later; dashboards cancelled later).

An extracted item matches a gold item if its evidence overlaps the gold utterances in time and shares task terms (one-to-one, greedy). Measured: recall, precision, owner/deadline/status accuracy on matched items, **invented owners/deadlines** (a value where gold is null), **suggestions promoted to agreed**, disagreement kept, cross-meeting final status. Run on the reference transcripts (extraction quality alone) and on the best ASR version (end to end). For ASR, a `speaker_label` owner is correct if that label's best diarization mapping is the gold owner.

## Results

<!-- BEGIN:actions_table -->
Generated 2026-12-16T17:33:09+0530 · LLM `qwen2.5-coder:7b` · ASR version `dictionary`

| Run | Gold matched | Extracted | Recall | Precision | Owner acc. | Deadline acc. | Status acc. | Invented owners | Invented deadlines | Suggestions → agreed | Disagreement kept | Cross-meeting status | s / meeting |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| reference/rules | 8/14 | 9 | 57.1% | 88.9% | 100.0% | 87.5% | 100.0% | 0 | 0 | 0 | — | 50.0% | 0.0 |
| reference/llm | 13/14 | 18 | 92.9% | 72.2% | 92.3% | 76.9% | 76.9% | 0 | 0 | 0 | 100.0% | 100.0% | 22.95 |
| asr/rules | 5/14 | 7 | 35.7% | 71.4% | 80.0% | 80.0% | 100.0% | 0 | 0 | 0 | — | 50.0% | 0.0 |
| asr/llm | 7/14 | 15 | 50.0% | 46.7% | 71.4% | 85.7% | 57.1% | 0 | 0 | 0 | — | 0.0% | 25.12 |
<!-- END:actions_table -->

### Effect of the v2 fixes

The first run (v1) exposed two bugs. One was introduced while fixing a duplicate-item issue: any first-person commitment in the next two turns counted as acceptance, so "I'll set up the Grafana dashboards" was taken as acceptance of the load-test suggestion that had just been declared unowned. That invented an owner, promoted a suggestion and swallowed the real dashboards item. The other was that cross-meeting linking was too strict to connect "Cancel Grafana dashboards" to "Set up the Grafana dashboards". Both were fixed with regression tests. **Because the fixes were found by looking at eval failures, the v2 numbers are optimistic**; v1 is kept in `evaluation/reports/intelligence/action_items_report_v1.json`.

<!-- BEGIN:actions_v1_vs_v2 -->
| Run (v1 → v2) | Recall | Precision | Owner acc. | Status acc. | Invented owners | Suggestions → agreed | Cross-meeting status |
|---|---:|---:|---:|---:|---:|---:|---:|
| reference/rules | 50.0% → 57.1% | 87.5% → 88.9% | 85.7% → 100.0% | 85.7% → 100.0% | 1 → 0 | 1 → 0 | 50.0% → 50.0% |
| reference/llm | 92.9% → 92.9% | 72.2% → 72.2% | 92.3% → 92.3% | 76.9% → 76.9% | 0 → 0 | 0 → 0 | 50.0% → 100.0% |
| asr/rules | 28.6% → 35.7% | 66.7% → 71.4% | 50.0% → 80.0% | 75.0% → 100.0% | 1 → 0 | 1 → 0 | 50.0% → 50.0% |
| asr/llm | 50.0% → 50.0% | 46.7% → 46.7% | 71.4% → 71.4% | 57.1% → 57.1% | 0 → 0 | 0 → 0 | 0.0% → 0.0% |
<!-- END:actions_v1_vs_v2 -->

### Per item

<!-- BEGIN:actions_items -->
| Run | Recording | Gold | Matched | Owner | Deadline | Status | owner/deadline/status |
|---|---:|---:|---:|---:|---:|---:|---:|
| reference/rules | ev01 | A1 | ✓ | Grace | March 6 | agreed | ok/ok/ok |
| reference/rules | ev01 | A2 | ✓ | — | — | proposed | ok/ok/ok |
| reference/rules | ev01 | A3 | ✓ | Arjun Mehta | — | agreed | ok/wrong/ok |
| reference/rules | ev01 | D1 | ✗ missed |  |  |  |  |
| reference/rules | ev02 | A4 | ✓ | Tomasz Nowak | March 20 | agreed | ok/ok/ok |
| reference/rules | ev02 | A5 | ✗ missed |  |  |  |  |
| reference/rules | ev02 | D2 | ✗ missed |  |  |  |  |
| reference/rules | ev03 | A6 | ✗ missed |  |  |  |  |
| reference/rules | ev03 | A7 | ✓ | Ravi Iyer | April 22 | agreed | ok/ok/ok |
| reference/rules | ev03 | D3 | ✗ missed |  |  |  |  |
| reference/rules | ev04 | A8 | ✓ | Arjun | October 16 | agreed | ok/ok/ok |
| reference/rules | ev04 | P1 | ✗ missed |  |  |  |  |
| reference/rules | ev05 | A9 | ✓ | Ravi | Friday | agreed | ok/ok/ok |
| reference/rules | ev05 | A10 | ✓ | — | — | proposed | ok/ok/ok |
| reference/llm | ev01 | A1 | ✓ | Grace Okonkwo | March 6 | agreed | ok/ok/ok |
| reference/llm | ev01 | A2 | ✓ | — | — | proposed | ok/ok/ok |
| reference/llm | ev01 | A3 | ✓ | Arjun Mehta | — | agreed | ok/wrong/ok |
| reference/llm | ev01 | D1 | ✗ missed |  |  |  |  |
| reference/llm | ev02 | A4 | ✓ | Tomasz Nowak | March 20 | agreed | ok/ok/ok |
| reference/llm | ev02 | A5 | ✓ | — | — | cancelled | ok/ok/ok |
| reference/llm | ev02 | D2 | ✓ | — | — | proposed | ok/wrong/wrong |
| reference/llm | ev03 | A6 | ✓ | — | — | proposed | wrong/wrong/wrong |
| reference/llm | ev03 | A7 | ✓ | Ravi Iyer | April 22 | agreed | ok/ok/ok |
| reference/llm | ev03 | D3 | ✓ | — | — | rejected | ok/ok/wrong |
| reference/llm | ev04 | A8 | ✓ | Arjun Mehta | October 16 | agreed | ok/ok/ok |
| reference/llm | ev04 | P1 | ✓ | — | — | proposed | ok/ok/ok |
| reference/llm | ev05 | A9 | ✓ | Ravi Iyer | Friday | agreed | ok/ok/ok |
| reference/llm | ev05 | A10 | ✓ | — | — | proposed | ok/ok/ok |
| asr/rules | ev01 | A1 | ✓ | Grace | March 6 | agreed | ok/ok/ok |
| asr/rules | ev01 | A2 | ✓ | — | — | proposed | ok/ok/ok |
| asr/rules | ev01 | A3 | ✓ | SPEAKER_03 | — | agreed | ok/wrong/ok |
| asr/rules | ev01 | D1 | ✗ missed |  |  |  |  |
| asr/rules | ev02 | A4 | ✓ | SPEAKER_02 | March 20 | agreed | ok/ok/ok |
| asr/rules | ev02 | A5 | ✗ missed |  |  |  |  |
| asr/rules | ev02 | D2 | ✗ missed |  |  |  |  |
| asr/rules | ev03 | A6 | ✗ missed |  |  |  |  |
| asr/rules | ev03 | A7 | ✗ missed |  |  |  |  |
| asr/rules | ev03 | D3 | ✗ missed |  |  |  |  |
| asr/rules | ev04 | A8 | ✓ | Origin | October 16 | agreed | wrong/ok/ok |
| asr/rules | ev04 | P1 | ✗ missed |  |  |  |  |
| asr/rules | ev05 | A9 | ✗ missed |  |  |  |  |
| asr/rules | ev05 | A10 | ✗ missed |  |  |  |  |
| asr/llm | ev01 | A1 | ✓ | Grace | March 6 | agreed | ok/ok/ok |
| asr/llm | ev01 | A2 | ✓ | — | — | proposed | ok/ok/ok |
| asr/llm | ev01 | A3 | ✓ | SPEAKER_03 | — | agreed | ok/wrong/ok |
| asr/llm | ev01 | D1 | ✗ missed |  |  |  |  |
| asr/llm | ev02 | A4 | ✗ missed |  |  |  |  |
| asr/llm | ev02 | A5 | ✗ missed |  |  |  |  |
| asr/llm | ev02 | D2 | ✗ missed |  |  |  |  |
| asr/llm | ev03 | A6 | ✓ | — | April 27th | proposed | wrong/ok/wrong |
| asr/llm | ev03 | A7 | ✗ missed |  |  |  |  |
| asr/llm | ev03 | D3 | ✓ | — | — | proposed | ok/ok/wrong |
| asr/llm | ev04 | A8 | ✗ missed |  |  |  |  |
| asr/llm | ev04 | P1 | ✗ missed |  |  |  |  |
| asr/llm | ev05 | A9 | ✓ | — | Friday | proposed | wrong/ok/wrong |
| asr/llm | ev05 | A10 | ✓ | — | — | proposed | ok/ok/ok |
<!-- END:actions_items -->

### Cross-meeting revisions

<!-- BEGIN:actions_cross -->
| Run | Case | Found | Final status | Correct | History entries |
|---|---:|---:|---:|---:|---:|
| reference/rules | X1 | True | revised | True | 2 |
| reference/rules | X2 | True | agreed | False | 1 |
| reference/llm | X1 | True | revised | True | 2 |
| reference/llm | X2 | True | cancelled | True | 2 |
| asr/rules | X1 | True | revised | True | 2 |
| asr/rules | X2 | True | agreed | False | 1 |
| asr/llm | X1 | True | proposed | False | 1 |
| asr/llm | X2 | True | agreed | False | 1 |
<!-- END:actions_cross -->

## Findings

1. **The safety rules held in every final run.** Zero invented owners, zero invented deadlines and zero suggestions promoted to "agreed", on reference and on ASR transcripts, for both extractors. In v1 the deterministic extractor violated it: one invented owner and one promoted suggestion, in both the reference and the ASR run, all from the same bug described above. That is why these rules are now covered by regression tests.
2. **The deterministic extractor is precise but misses 6 of the 14 items on clean transcripts.** It recognises requests and commitments but not decisions phrased as statements ("We keep Northwind for the launch", "We move the launch to March 28", "We are not hiring extra nurses") or reported cancellations ("Arjun asked me to say the dashboards are cancelled"). Because it missed that cancellation, its cross-meeting check X2 fails.
3. **LLM extraction plus the verifier finds almost everything on clean transcripts** (13 of 14 gold items) but adds extra items (precision about 72%), such as "Review the budget" and a duplicated Snowflake cap proposal. Its status errors are instructive: the launch move was left as "proposed", and "we are not hiring nurses" was labelled `rejected`, which is arguably a valid reading (a rejected proposal to hire) that the schema cannot tell apart from an agreed negative decision.
4. **Relative deadlines are not captured.** "Before the launch" is not stored as a deadline (only explicit dates and weekdays are). This is shown as "deadline not stated" rather than guessed.
5. **ASR errors propagate, and the verifier does not hide them.** On the ASR transcript, recall drops (dropped utterances in ev03/ev04/ev05, misheard words). Where ASR turned "Arjun" into "Origin", the owner is reported as "Origin", because that is what the evidence says. This is why owners from ASR transcripts are shown with their evidence and can be corrected by naming speakers; a glossary or larger STT model would fix the name itself.
6. **Cross-meeting revisions.** With LLM extraction on reference transcripts both revisions are tracked: the load test gains an owner and a deadline, and the dashboards are cancelled, with the earlier state kept in history. On ASR transcripts the rule extractor still tracked the load-test revision, but not the cancellation, which it misses on any transcript. LLM extraction on ASR missed ev02's items and tracked neither.

The table above is the honest summary: extraction is **safe** (it does not invent) but **incomplete**, and incompleteness grows with ASR error.
