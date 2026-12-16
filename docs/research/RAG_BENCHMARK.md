# Timestamp-grounded RAG benchmark

## What changed in the RAG path

- **Chunks are whole transcript segments** (`core/rag/segment_chunking.py`) carrying `recording_id`, `transcript_version`, speaker labels, exact `start_time`/`end_time`, `segment_ids` and per-segment provenance (speaker, timing, ASR confidence, flags). This metadata survives embedding, Chroma storage, BM25, rank fusion and generation. Chunk ids include the version, so re-indexing a new version replaces the old one.
- **Evidence is shown chronologically** to the model with recording title, meeting date, version and time range, so later revisions are visible as later.
- **Claim-level support replaces vocabulary overlap** (`core/rag/claim_support.py`). The answer is split into claims. Each claim's citations are resolved, and the best window of one or two segments inside the cited chunks is found. A claim is **supported** only if every number, date, negation and name in it occurs in that evidence (plus the recording's own title/date) and enough of its content words do. A wrong number is never "partially supported". Unsupported claims are **removed** from the answer and reported. If none remain, the system **abstains** explicitly.
- **Every kept claim carries its evidence** (recording, version, segment ids, speaker, start/end, quote), and the UI can play exactly that span of the original audio. No timestamp is shown for text that has none.
- **Uncertainty is stated**: unknown or anonymous speakers, low ASR confidence, missing timestamps, and segments whose automatic correction was rejected.

## Benchmark design (`evaluation/datasets/qa_benchmark.json`)

47 questions over the 5 independent eval meetings. Every question is asked against **all five** meetings at once, so retrieval must find the right meeting.

| Category | n | What it tests |
|---|---:|---|
| numeric | 12 | amounts, percentages, durations |
| action_owner | 4 | who owns a task, including "nobody" |
| deadline / multi_evidence | 1 / 4 | dates; answers that need two facts |
| decision / disagreement / attribution | 3 / 4 / 3 | decisions, dissent, who said what |
| revision / superseded / cancelled / cross_meeting_conflict | 3 / 3 / 1 / 1 | in-meeting corrections, later meetings superseding earlier ones |
| cross_meeting | 2 | facts spread across meetings |
| unanswerable | 6 | must abstain |

Each question has: id, recordings in scope, a rubric (required term groups and forbidden terms), gold evidence utterances (timestamps resolved from the references at run time), an answerability label, the required speaker where relevant, and its temporal context (for example "ev02 supersedes ev01 u09").

**Retrieval and answering are scored separately.** Retrieval: evidence recall@5 (time overlap between retrieved segments and gold utterances). Answering: rubric correctness, false abstention, abstention on unanswerable questions, evidence accuracy (does a kept claim's evidence overlap gold evidence), share of draft claims rejected, required speaker named, latency. Two transcript sources: `reference` (isolates RAG from ASR errors) and `asr` (the pipeline's own transcript, end to end).

## Results

<!-- BEGIN:qa_setup -->
Generated 2026-12-16T17:25:11+0530 · answer model `qwen2.5-coder:7b` · top-k 5 · embedding `all-MiniLM-L6-v2` · ASR transcript version `dictionary`.
<!-- END:qa_setup -->

<!-- BEGIN:qa_table -->
| Metric | reference | asr |
|---|---:|---:|
| Evidence recall@k | 98.8% | 95.1% |
| Evidence hit@k | 100.0% | 95.1% |
| Correct | 87.8% | 51.2% |
| Partial | 7.3% | 9.8% |
| Incorrect | 4.9% | 9.8% |
| False abstention | 0.0% | 29.3% |
| Draft correct (before checker) | 87.8% | 53.7% |
| Abstained on unanswerable | 100.0% | 100.0% |
| Answered unanswerable | 0.0% | 0.0% |
| Evidence accuracy | 90.2% | 93.1% |
| Draft claims rejected | 6.0% | 2.9% |
| Required speaker named | 80.0% | 33.3% |
| Abstentions on answerable: correct draft lost / wrong draft blocked / partial draft | 0 lost / 0 blocked / 0 partial | 1 lost / 11 blocked / 0 partial |
| Questions (answerable / unanswerable) | 41 / 6 | 41 / 6 |
<!-- END:qa_table -->

### By category (correct / n)

<!-- BEGIN:qa_categories -->
| Category | reference | asr |
|---|---:|---:|
| action_owner | 2/4 | 1/4 |
| attribution | 3/3 | 0/3 |
| cancelled | 0/1 | 0/1 |
| cross_meeting | 2/2 | 1/2 |
| cross_meeting_conflict | 1/1 | 1/1 |
| deadline | 1/1 | 1/1 |
| decision | 2/3 | 3/3 |
| disagreement | 4/4 | 1/4 |
| multi_evidence | 4/4 | 1/4 |
| numeric | 12/12 | 8/12 |
| revision | 2/3 | 1/3 |
| superseded | 3/3 | 3/3 |
| unanswerable | 6/6 | 6/6 |
<!-- END:qa_categories -->

### Old validator vs claim-level checker, on the same draft answers

Does each check flag drafts that the rubric marks wrong (higher is better), and how often does it flag drafts that are right (lower is better)?

<!-- BEGIN:qa_validator -->
| Transcript | Wrong drafts | Old validator flags wrong | Claim checker flags wrong | Correct drafts | Old validator flags correct (false alarm) | Claim checker flags correct (false alarm) |
|---|---:|---:|---:|---:|---:|---:|
| reference | 2 | 50.0% | 0.0% | 36 | 11.1% | 8.3% |
| asr | 15 | 73.3% | 73.3% | 22 | 4.5% | 4.5% |
<!-- END:qa_validator -->

### Checker v1 → v2

The first full run (v1) showed the checker rejecting correct drafts, turning them into false abstentions. Four causes were found by reading those failures:

1. Sentence-initial words ("According", "Roughly") were treated as names that had to appear in the evidence.
2. Meeting metadata (title, date) was not accepted as evidence.
3. The question's own subject ("…the Snowflake cap") had to reappear in the supporting window.
4. A claim with a mislabelled citation ([S4] instead of [S5]) was discarded even when another retrieved source supported it.

v2 fixes these with regression tests. Numbers, dates and negations are never exempted, and a corrected citation is reported as such. **These changes were informed by eval-set failures, so v2 is optimistic**; both runs are kept.

<!-- BEGIN:qa_v1_vs_v2 -->
| Metric (checker v1 → v2) | reference | asr |
|---|---:|---:|
| Evidence recall@k | 98.8% → 98.8% | 95.1% → 95.1% |
| Evidence hit@k | 100.0% → 100.0% | 95.1% → 95.1% |
| Correct | 73.2% → 87.8% | 39.0% → 51.2% |
| Partial | 7.3% → 7.3% | 7.3% → 9.8% |
| Incorrect | 4.9% → 4.9% | 7.3% → 9.8% |
| False abstention | 14.6% → 0.0% | 46.3% → 29.3% |
| Draft correct (before checker) | 87.8% → 87.8% | 53.7% → 53.7% |
| Abstained on unanswerable | 100.0% → 100.0% | 100.0% → 100.0% |
| Answered unanswerable | 0.0% → 0.0% | 0.0% → 0.0% |
| Evidence accuracy | 88.6% → 90.2% | 95.5% → 93.1% |
<!-- END:qa_v1_vs_v2 -->

### Latency

<!-- BEGIN:qa_performance -->
| Transcript | Index build s | Mean latency ms | Median ms | p95 ms | Retrieval mean ms |
|---|---:|---:|---:|---:|---:|
| reference | 8.42 | 9741.4 | 7818 | 20638 | 199.3 |
| asr | 0.43 | 6588.9 | 1882 | 26507 | 102.7 |
<!-- END:qa_performance -->

### Per-question results (including failures)

<!-- BEGIN:qa_per_question -->
| Q | Transcript | Category | Answerable | Gold evidence (time) | Recall | Outcome | Grounding | ms | Answer (truncated) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| q001 | reference | decision | yes | ev01/u03 10.9–15.9s; ev01/u05 22.5–26.9s | 100.0% | correct | SUPPORTED | 26483 | Northwind [S1]. |
| q002 | reference | numeric | yes | ev01/u02 5.8–10.6s; ev01/u11 47.2–53.6s | 100.0% | correct | SUPPORTED | 2149 | The approved Atlas budget at the kickoff meeting was 42,000 dollars, including the Northwind licence [S1]. |
| q003 | reference | action_owner | yes | ev01/u06 27.2–31.2s; ev01/u07 31.6–35.6s | 100.0% | correct | SUPPORTED | 6501 | Grace Okonkwo owns the PostgreSQL schema migration [S2]. |
| q004 | reference | deadline | yes | ev01/u06 27.2–31.2s; ev01/u07 31.6–35.6s | 100.0% | correct | SUPPORTED | 7818 | The schema migration was to be completed by March 6 [S2]. |
| q005 | reference | disagreement | yes | ev01/u04 16.3–22.2s | 100.0% | correct | PARTIALLY_SUPPORTED | 9358 | Arjun Mehta disagreed with dropping them completely and suggested keeping Northwind for the launch while revis |
| q006 | reference | action_owner | yes | ev01/u09 40.0–43.6s | 100.0% | incorrect | SUPPORTED | 11978 | Tomasz Nowak was assigned the load test [S2]. |
| q007 | reference | attribution | yes | ev01/u10 43.9–46.9s | 100.0% | correct | SUPPORTED | 13453 | Arjun Mehta said they would set up the Grafana dashboards [S1]. |
| q008 | reference | revision | yes | ev01/u11 47.2–53.6s | 100.0% | partial | SUPPORTED | 7029 | Yes, the Atlas budget figure was corrected during the kickoff [S1]. The corrected budget is 42,000 dollars [S2 |
| q009 | reference | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 13453 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q010 | reference | superseded | yes | ev02/u04 15.5–19.9s | 100.0% | correct | SUPPORTED | 13010 | The current launch date for Atlas is March 28 [S4]. |
| q011 | reference | decision | yes | ev02/u03 9.9–15.1s; ev02/u04 15.5–19.9s | 100.0% | partial | SUPPORTED | 7260 | The Atlas launch was moved from March 14 to March 28 due to the security review taking longer than expected [S |
| q012 | reference | superseded | yes | ev02/u05 20.2–24.0s | 100.0% | correct | SUPPORTED | 15060 | The latest Atlas budget is 38,500 dollars [S3]. |
| q013 | reference | superseded | yes | ev02/u06 24.4–29.7s; ev02/u07 30.1–32.8s | 100.0% | correct | SUPPORTED | 7530 | Tomasz Nowak owns the Atlas load test now [S3]. |
| q014 | reference | multi_evidence | yes | ev02/u06 24.4–29.7s; ev01/u08 35.9–39.6s | 100.0% | correct | SUPPORTED | 6902 | The Atlas load test is due by March 20 and will simulate 5,000 concurrent users [S4]. |
| q015 | reference | cancelled | yes | ev02/u08 33.2–40.3s; ev02/u09 40.6–43.8s | 100.0% | partial | SUPPORTED | 6877 | The Grafana dashboards were cancelled [S5]. Grace Okonkwo informed the team that Arjun had requested the cance |
| q016 | reference | numeric | yes | ev02/u02 5.0–9.6s | 100.0% | correct | SUPPORTED | 5760 | The schema migration finished on March 5, one day early, with no data loss [S4]. |
| q017 | reference | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 5950 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q018 | reference | cross_meeting_conflict | yes | ev01/u01 0.5–5.5s; ev02/u04 15.5–19.9s | 100.0% | correct | SUPPORTED | 7829 | The Atlas launch date changed from March 14 to March 28 [S3]. |
| q019 | reference | numeric | yes | ev03/u01 0.5–7.2s | 100.0% | correct | SUPPORTED | 13655 | 1,250 patients went through clinic intake last month [S3]. |
| q020 | reference | numeric | yes | ev03/u01 0.5–7.2s | 100.0% | correct | SUPPORTED | 5784 | The clinic intake volume rose by 15 percent [S3]. |
| q021 | reference | numeric | yes | ev03/u02 7.6–10.5s | 100.0% | correct | SUPPORTED | 5985 | The average triage queue time is 42 minutes [S2]. |
| q022 | reference | revision | yes | ev03/u07 25.0–29.8s | 100.0% | correct | SUPPORTED | 5202 | The consent-form pilot starts on April 27 [S3]. |
| q023 | reference | action_owner | yes | ev03/u05 17.3–21.0s; ev03/u07 25.0–29.8s | 100.0% | correct | SUPPORTED | 1573 | Dana Brooks owns the consent-form pilot [S4]. |
| q024 | reference | multi_evidence | yes | ev03/u08 29.7–31.5s | 100.0% | correct | SUPPORTED | 2023 | Ravi Iyer will prepare the pilot training slides by April 22 [S5]. |
| q025 | reference | decision | yes | ev03/u09 31.8–36.1s | 100.0% | correct | SUPPORTED | 1363 | No, the clinic is not hiring extra nurses this quarter [S2]. That decision stands [S2]. |
| q026 | reference | disagreement | yes | ev03/u06 21.3–24.7s | 100.0% | correct | SUPPORTED | 1803 | Ravi Iyer had concerns about starting the pilot in April because training takes at least ten days [S3]. |
| q027 | reference | numeric | yes | ev03/u10 36.5–40.0s | 100.0% | correct | SUPPORTED | 1476 | The target triage time is under 25 minutes [S3]. |
| q028 | reference | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 1135 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q029 | reference | numeric | yes | ev04/u01 0.5–4.9s | 100.0% | correct | SUPPORTED | 1039 | Third-quarter revenue came in at 2.4 million dollars, slightly above plan [S3]. |
| q030 | reference | revision | yes | ev04/u02 5.3–13.4s | 100.0% | correct | SUPPORTED | 1042 | The churn rate this quarter was 3.2 percent [S3]. |
| q031 | reference | numeric | yes | ev04/u03 13.7–19.1s | 100.0% | correct | SUPPORTED | 16137 | According to the evidence, Snowflake cloud spend grew to 86,000 dollars [S3]. |
| q032 | reference | disagreement | yes | ev04/u05 23.5–27.8s; ev04/u06 28.2–32.0s; ev04/u07 32.3–37.8s | 100.0% | correct | PARTIALLY_SUPPORTED | 16220 | No, a Snowflake spending cap was not agreed for next quarter [S3].  (1 statement(s) from the draft answer were |
| q033 | reference | attribution | yes | ev04/u04 19.5–23.1s | 100.0% | correct | SUPPORTED | 20638 | Liam Carter proposed capping Snowflake at 70,000 dollars next quarter [S4]. |
| q034 | reference | multi_evidence | yes | ev04/u07 32.3–37.8s; ev04/u08 38.1–40.8s | 100.0% | correct | SUPPORTED | 15993 | Arjun Mehta is sending the Snowflake usage breakdown by October 16 [S5]. |
| q035 | reference | numeric | yes | ev04/u09 41.2–45.6s | 100.0% | correct | SUPPORTED | 8613 | The Stripe fee renegotiation saved 12,000 dollars this year [S4]. |
| q036 | reference | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 15353 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q037 | reference | attribution | yes | ev04/u06 28.2–32.0s | 100.0% | correct | SUPPORTED | 24206 | Mei Lin suggested 78,000 as a compromise for the Snowflake cap [S5]. |
| q038 | reference | numeric | yes | ev05/u01 0.5–7.5s | 100.0% | correct | SUPPORTED | 17572 | 47 minutes [S4]. |
| q039 | reference | numeric | yes | ev05/u06 24.4–27.9s | 100.0% | correct | SUPPORTED | 13578 | According to the evidence, roughly 3,100 orders failed during the checkout outage [S4]. |
| q040 | reference | disagreement | yes | ev05/u03 12.8–14.1s; ev05/u04 14.0–19.4s; ev05/u05 19.8–24.1s | 100.0% | correct | SUPPORTED | 30182 | The root cause of the checkout outage was debated between Ravi Iyer and Dana Brooks [S4]. Ravi Iyer believed t |
| q041 | reference | multi_evidence | yes | ev05/u07 28.2–32.1s; ev05/u08 32.5–32.5s | 100.0% | correct | SUPPORTED | 8046 | Ravi Iyer will add the Redis memory alert by Friday [S5]. |
| q042 | reference | action_owner | yes | ev05/u09 32.9–35.2s; ev05/u10 35.6–39.9s | 100.0% | incorrect | SUPPORTED | 13466 | Dana Brooks [S2]. |
| q043 | reference | numeric | yes | ev05/u02 7.8–12.5s | 100.0% | correct | SUPPORTED | 5308 | PagerDuty paged the on-call engineer after eleven minutes during the outage [S4]. |
| q044 | reference | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 5335 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q045 | reference | cross_meeting | yes | ev02/u08 33.2–40.3s; ev05/u02 7.8–12.5s | 100.0% | correct | PARTIALLY_SUPPORTED | 8641 | *Atlas follow-up (2026-03-09)**: Grace Okonkwo informed the team that Arjun had requested to cancel the Grafan |
| q046 | reference | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 14633 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q047 | reference | cross_meeting | yes | ev02/u06 24.4–29.7s; ev02/u07 30.1–32.8s | 50.0% | correct | SUPPORTED | 7444 | After the follow-up meeting, Tomasz is responsible for running the load test with 5,000 users by March 20 [S4] |
| q001 | asr | decision | yes | ev01/u03 10.9–15.9s; ev01/u05 22.5–26.9s | 100.0% | correct | SUPPORTED | 6363 | North Wind was chosen for the Atlas launch [S2]. |
| q002 | asr | numeric | yes | ev01/u02 5.8–10.6s; ev01/u11 47.2–53.6s | 100.0% | correct | SUPPORTED | 26507 | The approved Atlas budget at the kickoff meeting was $42,000, including the North Wind license [S1]. |
| q003 | asr | action_owner | yes | ev01/u06 27.2–31.2s; ev01/u07 31.6–35.6s | 100.0% | correct | SUPPORTED | 28546 | Grace owns the PostgreSQL schema migration [S2]. |
| q004 | asr | deadline | yes | ev01/u06 27.2–31.2s; ev01/u07 31.6–35.6s | 100.0% | correct | SUPPORTED | 25128 | The schema migration was to be completed by March 6 [S2]. |
| q005 | asr | disagreement | yes | ev01/u04 16.3–22.2s | 100.0% | partial | PARTIALLY_SUPPORTED | 20518 | SPEAKER_03 disagreed with dropping them completely and suggested revisiting Helix Labs in the third quarter [S |
| q006 | asr | action_owner | yes | ev01/u09 40.0–43.6s | 100.0% | incorrect | SUPPORTED | 13355 | Tomasz was assigned the load test by March 20 [S3]. |
| q007 | asr | attribution | yes | ev01/u10 43.9–46.9s | 100.0% | incorrect | SUPPORTED | 20357 | SPEAKER_03 said they would set up the Grafana dashboards before the launch [S1]. |
| q008 | asr | revision | yes | ev01/u11 47.2–53.6s | 100.0% | correct | SUPPORTED | 28040 | Yes, the Atlas budget figure was corrected during the kickoff [S1]. The corrected budget was $42,000, not $44, |
| q009 | asr | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 25956 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q010 | asr | superseded | yes | ev02/u04 15.5–19.9s | 100.0% | correct | SUPPORTED | 18895 | The current launch date for Atlas is March 28 [S4]. |
| q011 | asr | decision | yes | ev02/u03 9.9–15.1s; ev02/u04 15.5–19.9s | 100.0% | correct | SUPPORTED | 32797 | The Atlas launch was moved from March 14 to March 28 because the security review for North Wind required an ad |
| q012 | asr | superseded | yes | ev02/u05 20.2–24.0s | 100.0% | correct | SUPPORTED | 7156 | The latest Atlas budget is $38,500 [S3]. |
| q013 | asr | superseded | yes | ev02/u06 24.4–29.7s; ev02/u07 30.1–32.8s | 100.0% | correct | SUPPORTED | 6881 | Tomasz owns the Atlas load test now [S3]. |
| q014 | asr | multi_evidence | yes | ev02/u06 24.4–29.7s; ev01/u08 35.9–39.6s | 100.0% | correct | SUPPORTED | 1634 | The Atlas load test is due by March 20 and will simulate 5,000 users [S3]. |
| q015 | asr | cancelled | yes | ev02/u08 33.2–40.3s; ev02/u09 40.6–43.8s | 100.0% | partial | SUPPORTED | 1817 | The Grafana dashboards were cancelled [S5]. Arjun informed the team that the dashboards were cancelled, and th |
| q016 | asr | numeric | yes | ev02/u02 5.0–9.6s | 100.0% | correct | SUPPORTED | 1412 | The schema migration finished on March 5, one day early, with no daughter loss [S4]. |
| q017 | asr | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 636 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q018 | asr | cross_meeting_conflict | yes | ev01/u01 0.5–5.5s; ev02/u04 15.5–19.9s | 100.0% | correct | SUPPORTED | 1197 | The Atlas launch date changed from March 14 to March 28 [S4]. |
| q019 | asr | numeric | yes | ev03/u01 0.5–7.2s | 100.0% | correct | SUPPORTED | 1715 | 1,250 patients went through clinic intake last month [S4]. |
| q020 | asr | numeric | yes | ev03/u01 0.5–7.2s | 100.0% | correct | SUPPORTED | 2373 | The clinic intake volume rose by 15% last month [S3]. |
| q021 | asr | numeric | yes | ev03/u02 7.6–10.5s | 100.0% | correct | SUPPORTED | 1176 | The average triage queue time is 42 minutes [S3]. |
| q022 | asr | revision | yes | ev03/u07 25.0–29.8s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 870 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q023 | asr | action_owner | yes | ev03/u05 17.3–21.0s; ev03/u07 25.0–29.8s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 822 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q024 | asr | multi_evidence | yes | ev03/u08 29.7–31.5s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 420 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q025 | asr | decision | yes | ev03/u09 31.8–36.1s | 100.0% | correct | SUPPORTED | 1903 | No, the clinic is not hiring extra nurses this quarter, as stated by SPEAKER_05 in the meeting on 2026-04-14 [ |
| q026 | asr | disagreement | yes | ev03/u06 21.3–24.7s | 100.0% | partial | SUPPORTED | 2552 | SPEAKER_01 had concerns about starting the pilot in April because training takes at least 10 days, and the pil |
| q027 | asr | numeric | yes | ev03/u10 36.5–40.0s | 0.0% | incorrect | SUPPORTED | 1194 | The target triage time is 42 minutes [S4]. |
| q028 | asr | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 1085 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q029 | asr | numeric | yes | ev04/u01 0.5–4.9s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 884 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q030 | asr | revision | yes | ev04/u02 5.3–13.4s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 2106 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q031 | asr | numeric | yes | ev04/u03 13.7–19.1s | 100.0% | correct | SUPPORTED | 2091 | Snowflake cloud spend grew to $86,000, mostly from the new reports [S3]. |
| q032 | asr | disagreement | yes | ev04/u05 23.5–27.8s; ev04/u06 28.2–32.0s; ev04/u07 32.3–37.8s | 100.0% | correct | SUPPORTED | 2301 | No, a Snowflake spending cap was not agreed for next quarter [S3]. The discussion in  indicates that the cap w |
| q033 | asr | attribution | yes | ev04/u04 19.5–23.1s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 917 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q034 | asr | multi_evidence | yes | ev04/u07 32.3–37.8s; ev04/u08 38.1–40.8s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 1331 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q035 | asr | numeric | yes | ev04/u09 41.2–45.6s | 0.0% | false_abstention | INSUFFICIENT_EVIDENCE | 854 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q036 | asr | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 499 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q037 | asr | attribution | yes | ev04/u06 28.2–32.0s | 100.0% | incorrect | SUPPORTED | 1283 | SPEAKER_03 suggested $78,000 as a compromise for the Snowflake cap [S5]. |
| q038 | asr | numeric | yes | ev05/u01 0.5–7.5s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 2989 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q039 | asr | numeric | yes | ev05/u06 24.4–27.9s | 100.0% | correct | SUPPORTED | 2616 | According to the evidence, roughly 3,100 orders failed during the checkout outage [S4]. |
| q040 | asr | disagreement | yes | ev05/u03 12.8–14.1s; ev05/u04 14.0–19.4s; ev05/u05 19.8–24.1s | 100.0% | partial | SUPPORTED | 1882 | The root cause of the checkout outage was not conclusively determined [S4]. Both SPEAKER_00 and SPEAKER_01 pre |
| q041 | asr | multi_evidence | yes | ev05/u07 28.2–32.1s; ev05/u08 32.5–32.5s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 1716 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q042 | asr | action_owner | yes | ev05/u09 32.9–35.2s; ev05/u10 35.6–39.9s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 859 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q043 | asr | numeric | yes | ev05/u02 7.8–12.5s | 100.0% | correct | SUPPORTED | 2153 | PagerDuty took 11 minutes to page the on-call engineer during the outage [S4]. |
| q044 | asr | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 496 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q045 | asr | cross_meeting | yes | ev02/u08 33.2–40.3s; ev05/u02 7.8–12.5s | 100.0% | false_abstention | INSUFFICIENT_EVIDENCE | 479 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q046 | asr | unanswerable | no | — | — | correct_abstention | INSUFFICIENT_EVIDENCE | 836 | I could not find enough evidence in the selected recordings or documents to answer that question. |
| q047 | asr | cross_meeting | yes | ev02/u06 24.4–29.7s; ev02/u07 30.1–32.8s | 100.0% | correct | SUPPORTED | 2080 | Tomasz is responsible for running the load test with 5,000 users by March 20 [S3]. |
<!-- END:qa_per_question -->

## Findings

1. **Retrieval is not the bottleneck at this scale.** Evidence recall@5 is about 99% on reference transcripts and 95% on ASR transcripts across five meetings. Errors come from what the transcript says, not from finding it. (Five short meetings is an easy retrieval problem; see LIMITATIONS.)
2. **On clean transcripts the system is accurate and abstains correctly.** 36 of 41 answerable questions are fully correct, and all 6 unanswerable questions were refused, with no hallucinated answers. Superseded information is handled: "current launch date", "latest budget" and "who owns the load test now" all return the later meeting's value.
3. **The claim checker's value shows on ASR transcripts.** Of 41 drafts generated from the ASR transcript, 15 were wrong. The checker blocked 11 of them (replacing them with an explicit "not enough evidence") and discarded 1 correct draft, which contained invented clock times. As a result only 9.8% of final ASR answers are wrong, against 37% of drafts. Saying "I don't know" is the correct behaviour when the transcript lost the fact: ev04's revenue sentence was never transcribed.
4. **It does not catch relational errors.** The 2 wrong answers that survive on reference transcripts use the right words in the wrong relation. "Tomasz was assigned the load test" is true only after the *later* meeting, but the question asked about the kickoff. "Dana owns the retry backoff": Dana suggested it, but nobody owns it. Every critical token in those claims appears in the evidence, so a lexical checker passes them. This is the main open problem (an entailment model is the natural next step; `NLIScorer` exists but was not evaluated). The old vocabulary-overlap validator flagged one of these two, but by chance: it also flags 11% of correct answers.
5. **Who-said-what depends on speaker naming.** With reference speaker names, the required speaker is named in 80% of attribution answers. With diarization labels only 33%: the system correctly says `SPEAKER_03` rather than guessing a name. Assigning names in the UI (stored as a new transcript version) is the intended path.
6. **v2 fixes removed every false abstention on reference transcripts** (15% → 0%) without letting a wrong number through (regression-tested). On ASR, false abstentions fell from 46% to 29%; most that remain are correct refusals of wrong drafts (point 3). These fixes were informed by the eval run, so the v2 numbers are optimistic.

**Latency.** The table above is from the v2 run, which shared the local model with two other benchmark processes, so it is inflated. The v1 run, which had the model mostly to itself, measured a median of about 1.8 s per question (p95 about 3.0 s) on reference transcripts, and about 50–65 ms for retrieval. Generation by the local 7B model dominates.
