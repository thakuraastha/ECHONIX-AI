# Correction error analysis: raw vs dictionary vs LLM

Question: does correction make transcripts more *accurate*, or only more *readable*?

## Configurations (all scored against the same references, same normalisation)

| Config | What it is |
|---|---|
| `raw` | faster-whisper output (v1) |
| `dictionary` | raw + entries learned **only from dev recordings** (word-boundary safe) |
| `llm` | dictionary + segment-level LLM correction, **no guard**. This mirrors what the original pipeline allowed, but per segment, so alignment can be measured. |
| `llm_guarded` | dictionary + LLM correction where edits that change numbers, dates, negations or non-glossary names, or rewrite more than 50 % of a segment, are rejected and kept for review |

Every configuration is an immutable `TranscriptVersion` with its full edit history in `evaluation/reports/transcription/versions/<recording>/<config>.json`. "Corrected" and "introduced" are computed by aligning raw and corrected text to the reference and comparing error positions.

## Results (eval split)

<!-- BEGIN:correction_table -->
| Config (eval) | Raw errors fixed | New errors introduced | Critical fixed | Critical introduced | Inserted words | Changed but still wrong | LLM edits accepted | LLM edits rejected |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| dictionary | 1 | 0 | 1 | 0 | 0 | 0 | — | — |
| llm | 6 | 17 | 4 | 1 | 17 | 13 | 9 | 0 |
| llm_guarded | 1 | 0 | 1 | 0 | 0 | 0 | 1 | 8 |
<!-- END:correction_table -->

WER and critical-fact rates for each configuration are in [TRANSCRIPTION_EVALUATION.md](TRANSCRIPTION_EVALUATION.md#results).

### Examples (generated from the stored versions)

<!-- BEGIN:correction_examples -->
- **ev01 / llm** fixed: `∅ → post (ref#73)`; introduced: `∅ → ql (ref#74)`, `∅ → griss (ref#74)`
  - rejected `s0005`: “Grace, can you migrate the post-GerSQL schema by March 6?” → “Grace, can you migrate the post-Griss QL schema by March 6?” (`meaning_change:names:{"removed": ["gersql"], "added": ["griss", "ql"]}`)
- **ev02 / llm** fixed: `tomasz → tomash (ref#63)`; introduced: none
- **ev02 / llm_guarded** fixed: `tomasz → tomash (ref#63)`; introduced: none
- **ev03 / llm** fixed: none; introduced: `∅ → stands (ref#75)`, `∅ → this (ref#75)`, `∅ → quarter (ref#75)`, `∅ → decision (ref#75)`, `∅ → not (ref#75)`
  - rejected `s0001`: “The triage Q average is 42 minutes which is too long, but we pilot that on the second” → “The triage Q average is 42 minutes which is too long, but we pilot that on the second floo” (`meaning_change:numbers:{"removed": [], "added": ["1", "10", "2", "27",`)
  - rejected `s0002`: “floor first, the second are about April, training takes at least 10 days, then the pilot” → “We are not hiring extra nurses this quarter, that decision stands.” (`meaning_change:numbers:{"removed": ["1", "10", "2"], "added": []}`)
  - rejected `s0003`: “starts the 27th of April instead.” → “Dana still owns this.” (`meaning_change:numbers:{"removed": ["27", "27"], "added": []}`)
  - rejected `s0007`: “Separately, the Strypherine Egociation saved $12,000 this year.” → “Separately, the Stryfferine Egociation saved $12,000 this year.” (`meaning_change:names:{"removed": ["strypherine"], "added": ["stryfferi`)
- **ev05 / llm** fixed: `14 → 14.5 (ref#10)`, `∅ → hey (ref#13)`, `14 → 14.52 (ref#13)`, `52 → your (ref#14)`; introduced: `∅ → your (ref#14)`, `∅ → hey (ref#14)`
  - rejected `s0000`: “On the 12th of November, check out was down for 47 minutes, from 14.5 to 14.52.” → “On the 12th of November, check out was down for 47 minutes, from 14:50 to 14:52.” (`meaning_change:numbers:{"removed": ["14.5", "14.52"], "added": ["14", `)
<!-- END:correction_examples -->

### Dictionary entries learned from dev

<!-- BEGIN:dictionary_entries -->
| Wrong (as heard) | Canonical | Learned from |
|---|---:|---:|
| `Post-Griss Ql` | PostgreSQL | dev01 |
| `post-griss QL` | PostgreSQL | dev01 |
| `post-griss ql` | PostgreSQL | dev01 |
| `Tomash` | Tomasz | dev01 |
| `tomash` | Tomasz | dev01 |
| `Arjen made a` | Arjun Mehta | dev01 |
| `arjen made a` | Arjun Mehta | dev01 |
| `Arjen Made A` | Arjun Mehta | dev01 |
| `Grafander` | Grafana | dev02 |
| `grafander` | Grafana | dev02 |
| `Paige A Duty` | PagerDuty | dev02 |
| `Paige a duty` | PagerDuty | dev02 |
| `paige a duty` | PagerDuty | dev02 |
| `madeleine` | Mei Lin | dev02 |
| `Madeleine` | Mei Lin | dev02 |
<!-- END:dictionary_entries -->

## Findings

1. **The dictionary is precise but did not generalise here.** On dev it removed all name errors and introduced none (that is where it was learned, so this is expected). On eval it fixed only one error (Tomash → Tomasz). whisper-tiny mis-hears the same term differently in a different acoustic context: PostgreSQL was "Post-Griss Ql" in dev but "post-GerSQL" in eval, and Northwind was transcribed correctly in dev (so no entry was learned) but as "North Wind" in eval. Learned misspellings are brittle. A glossary given to STT (hotwords / initial prompt) or a larger model is the better lever; neither was tested here.
2. **Unguarded LLM correction made the transcript worse, broke alignment and invented a value.** On eval it fixed 6 raw errors but introduced 17 new ones, and left 13 errors changed-but-still-wrong. The main failure mode was on noisy ev03: the model moved each segment's text into its neighbour's id ("starts the 27th of April instead." became "Dana still owns this."; "We are not hiring extra nurses…" was moved two segments early), so sentences became attached to the wrong audio times. A whole-string correction (the original design) would make this invisible; here it is caught because ids and timestamps are fixed. It also replaced one misrecognised name with another ("Strypherine" → "Stryfferine", "post-GerSQL" → "post-Griss QL"). Most tellingly, in ev05 it "corrected" the ASR's `14.5 to 14.52` to **14:50** to 14:52, while the speaker said **14:05**: a plausible, well-formatted, wrong time. Note that the token-level metric still credits the unguarded LLM with fewer number errors (19.6% → 13.7%): it rewards "14:52" matching and scores "14:50" as half right, and it cannot see text attached to the wrong timestamp. Token metrics alone would have recommended the unsafe configuration.
3. **The guard prevented every introduced error, including the invented time.** Guarded correction introduced zero new errors and kept alignment. Of its 9 proposed edits, 8 were rejected (each changed a number or a name) and 1 harmless edit was accepted, so its net effect equals the dictionary configuration. The cost is that it also blocks any legitimate numeric fix. Rejected edits are surfaced in the UI (*Corrections → Rejected automatic edits*) for a person to accept or ignore.
4. **A more readable transcript is not a more accurate one.** The LLM output reads better (casing, punctuation, plausible words) while having a higher WER and wrong timing on the hardest recording. The product therefore defaults to `llm_correction = false`. When enabled, it runs guarded, and the original STT output is always retained.

The analysis covers 5 short eval recordings and one LLM. The direction of the findings (unguarded rewriting introduces errors and misalignment; the guard is conservative) is consistent across recordings, but the magnitudes are not statistically established.
