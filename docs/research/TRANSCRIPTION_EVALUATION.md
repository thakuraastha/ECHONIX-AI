# Transcription evaluation

## Dataset

**7 recordings** (2 dev, 5 eval) plus derived long recordings for reliability tests. They are scripted meetings synthesised locally:

| Property | Coverage |
|---|---|
| Speakers | 2–4 per meeting, 9 distinct synthetic voices (US, UK, Irish, Indian, Australian, South African English) |
| Domain terminology | Kubernetes, PostgreSQL, Terraform, Grafana, PagerDuty, Redis, Snowflake, Epic, SOC 2, Stripe, triage |
| Names | People (Priya Raman, Tomasz Nowak, Grace Okonkwo, …) and organisations (Northwind, Helix Labs) |
| Numbers, dates, deadlines | Amounts (42,000; 2.4 million; 3,100), percentages, times (14:05), dates (March 14, April 27, October 16), weekdays |
| Interruptions | Overlapping speech (0.4–0.6 s overlaps) in ev03 and ev05 |
| Disagreement | ev01 (vendor), ev04 (spending cap), ev05 (root cause) |
| Revised statements | In-utterance self-correction (ev04 churn 3.7 → 3.2 %; ev01 budget 44,000 → 42,000), later revisions (ev03 pilot April 20 → 27), cross-meeting revisions (ev01 → ev02 launch date, budget, owner, cancellation) |
| Background noise | Pink 18 dB (dev02), brown 15 dB (ev03), white 12 dB (ev05); others clean |
| Lengths | 29–57 s individual meetings; 4-minute and 12-minute concatenations for reliability |

**Splits.** `dev` (dev01, dev02) is used only to learn dictionary entries and tune the diarization threshold. `eval` (ev01–ev05) is never used for tuning. Eval speech totals 3.9 minutes and 590 reference words; this is small, see [LIMITATIONS.md](LIMITATIONS.md).

**Provenance, consent and licence.** The dialogue was written for this project (no third-party text). Audio is generated with Apple's macOS `say` voices by `evaluation/datasets/build_audio.py` and is not committed. No real person is recorded, so no consent from data subjects is needed. All people, companies and figures are fictional. The scripts and annotations follow the repository licence. The generated audio is for internal evaluation only and should not be redistributed, because it is produced by Apple's voices. Each reference file records the generator, OS version, sample rate and the audio's SHA-256.

## Conventions

- **Reference text** is the script each voice was asked to read. Timestamps are measured from the rendered audio (voiced region of each clip), so they are exact by construction.
- **Verification label.** Every reference is marked `verification: "script-derived … not yet human-listened"`. The text is what the TTS was *asked* to say. If a voice mispronounced a word, the reference and the audio would disagree; no human listened to confirm. This is weaker than a manually verified transcript and is stated as such.
- **Normalisation** (applied identically to reference and every hypothesis, `evaluation/asr_metrics.py`): lower-case; punctuation removed; `$42,000` ≡ `42,000 dollars` ≡ `forty-two thousand dollars`; `%` ≡ `percent`; ordinals `6th`/`sixth` ≡ `6`; `the 6 of March` ≡ `March 6`; British/American spelling variants (`licence`/`license`, …); hyphens split; fillers (`um`, `uh`) dropped. Formatting differences are not errors; changed values are.
- **Critical-fact classes**: numbers (any numeric token), dates (months, weekdays, today/tomorrow), names (glossary tokens), negations (`not`, `no`, `never`, `n't` …). A critical-fact error is any non-match of a critical reference token in the alignment.
- **Meaning-changing substitution**: a substitution, insertion or deletion that involves a number, date or negation in either the reference or the hypothesis.
- **Uncertainty labels in the product**: `UNKNOWN` speaker (no diarization), `SPEAKER_nn` (anonymous label), `low ASR confidence` (avg log-prob < −1.0), `end_time_estimated` (pasted text), `llm_edit_rejected`, `partial` versions.

## Metrics

WER/CER on normalised text; per-class critical-fact error rates; count of meaning-changing substitutions; speaker attribution error (each reference utterance is assigned the hypothesis label with maximum time overlap, labels are mapped to people by the best one-to-one assignment, and `UNKNOWN` always counts as an error); median and p90 absolute start-time offset between reference utterances and the nearest segment start.

## Results

<!-- BEGIN:transcription_setup -->
Generated 2026-12-15T23:50:53+0530 · STT `faster-whisper` model `tiny` (cpu, int8) · LLM `qwen2.5-coder:7b` (temperature 0.0) · diarization threshold 0.5 (tuned on dev) · dictionary: 15 entries learned from dev01, dev02.
<!-- END:transcription_setup -->

**Eval split** (5 recordings, never used for tuning):

<!-- BEGIN:transcription_table -->
| Config | Ref words | WER | CER | Numbers err | Dates err | Names err | Negations err | Critical-fact err | Meaning-changing subs | Speaker attribution err |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| raw | 590 | 24.9% | 19.2% | 19.6% | 11.1% | 48.5% | 10.0% | 25.9% | 14 | 40.0% |
| dictionary | 590 | 24.8% | 19.1% | 19.6% | 11.1% | 45.5% | 10.0% | 25.0% | 14 | 40.0% |
| llm | 590 | 26.8% | 20.2% | 13.7% | 11.1% | 45.5% | 10.0% | 22.3% | 13 | 40.0% |
| llm_guarded | 590 | 24.8% | 19.1% | 19.6% | 11.1% | 45.5% | 10.0% | 25.0% | 14 | 40.0% |
<!-- END:transcription_table -->

**Dev split** (dictionary and diarization threshold were fit here, so these numbers are optimistic by design):

<!-- BEGIN:transcription_table_dev -->
| Config | Ref words | WER | CER | Numbers err | Dates err | Names err | Negations err | Critical-fact err | Meaning-changing subs | Speaker attribution err |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| raw | 169 | 14.2% | 5.1% | 10.0% | 0.0% | 37.0% | 0.0% | 25.6% | 1 | 23.8% |
| dictionary | 169 | 3.0% | 2.0% | 10.0% | 0.0% | 0.0% | 0.0% | 2.3% | 1 | 23.8% |
| llm | 169 | 3.0% | 2.0% | 10.0% | 0.0% | 0.0% | 0.0% | 2.3% | 1 | 23.8% |
| llm_guarded | 169 | 3.0% | 2.0% | 10.0% | 0.0% | 0.0% | 0.0% | 2.3% | 1 | 23.8% |
<!-- END:transcription_table_dev -->

**Per recording:**

<!-- BEGIN:transcription_per_recording -->
| Recording | Split | Noise | Length | WER raw | WER dict | WER llm | WER llm_guarded | Speaker err | Speakers found/true | Median start offset (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| dev01 | dev | clean | 43s | 14.9% | 1.1% | 1.1% | 1.1% | 33.3% | 5/3 | 0.15 |
| dev02 | dev | pink 18 dB | 29s | 13.3% | 5.3% | 5.3% | 5.3% | 14.3% | 4/3 | 0.048 |
| ev01 | eval | clean | 57s | 9.2% | 9.2% | 9.9% | 9.2% | 33.3% | 8/4 | 0.067 |
| ev02 | eval | clean | 46s | 8.6% | 7.8% | 7.8% | 7.8% | 30.0% | 7/3 | 0.096 |
| ev03 | eval | brown 15 dB | 41s | 42.2% | 42.2% | 54.1% | 42.2% | 60.0% | 6/3 | 0.984 |
| ev04 | eval | clean | 46s | 31.1% | 31.1% | 31.1% | 31.1% | 66.7% | 6/3 | 0.203 |
| ev05 | eval | white 12 dB | 41s | 38.5% | 38.5% | 36.8% | 38.5% | 10.0% | 4/4 | 0.435 |
<!-- END:transcription_per_recording -->

### What the numbers say

- **whisper-tiny's errors concentrate on exactly the facts that matter.** Overall eval WER is about 25 %, but name tokens fail about 48 % of the time, numbers about 20 % and dates about 11 %. A transcript can read fluently while carrying wrong owners and figures.
- **Noise and overlap cause whole-utterance loss, not just word errors.** In ev04 the opening sentence (revenue 2.4 million) was dropped entirely by VAD/decoding. In noisy ev03 the overlap merged turns and the April 20 statement disappeared. Deletions of whole facts are the dominant failure on the hardest recordings.
- **Timing is preserved well.** The median start offset is reported per recording. Segment boundaries from STT line up with utterances to within a fraction of a second on clean audio.
- **Speaker attribution is the weakest link.** The local spectral-clustering diarizer over-segments (finds more speakers than there are) and cannot split merged turns. Attribution error is reported above and is why the product never shows a name a person did not assign.
- The dictionary/LLM comparison is analysed in [CORRECTION_ERROR_ANALYSIS.md](CORRECTION_ERROR_ANALYSIS.md).

### Computational cost (per recording)

<!-- BEGIN:asr_performance -->
| Recording | STT s | STT real-time factor | Dictionary s | LLM s | LLM guarded s |
|---|---:|---:|---:|---:|---:|
| dev01 | 5.72 | 0.1317 | 0.0009 | 28.83 | 19.13 |
| dev02 | 6.86 | 0.2374 | 0.0145 | 16.42 | 14.32 |
| ev01 | 4.67 | 0.0813 | 0.0049 | 31.07 | 23.82 |
| ev02 | 7.93 | 0.1719 | 0.0016 | 20.71 | 20.31 |
| ev03 | 3.97 | 0.0971 | 0.0103 | 13.6 | 12.93 |
| ev04 | 8.74 | 0.1883 | 0.0069 | 17.52 | 18.72 |
| ev05 | 11.72 | 0.2873 | 0.028 | 19.78 | 18.68 |
<!-- END:asr_performance -->

STT real-time factor is wall time ÷ audio duration on CPU with the tiny model (lower is faster). LLM correction time is dominated by the local 7B model.
