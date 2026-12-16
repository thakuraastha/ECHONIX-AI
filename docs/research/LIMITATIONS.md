# Limitations

Stated plainly so no result is read as stronger than it is.

## Data

- **Synthetic speech.** All evaluation audio is text-to-speech from macOS voices reading scripts. Real meetings have accents, disfluencies, crosstalk, room acoustics, far-field microphones and laughter that TTS does not reproduce. Real-world WER, diarization and downstream accuracy will be worse, probably much worse for diarization.
- **References are script-derived, not human-verified.** The reference text is what the voice was asked to say. A mispronunciation by the TTS would count as an ASR error. No human listened to the audio (each reference is labelled accordingly).
- **Small.** 5 eval recordings, 3.9 minutes, 590 reference words, 47 questions, 14 gold action items, 41 summary facts. Each benchmark ran once. **No confidence intervals.** One QA question is 2.4 points, one action item about 7 points.
- **One author wrote the scripts, questions and rubrics.** Rubrics are term-based (required/forbidden term groups). A correct paraphrase that avoids the expected terms scores as wrong, and a wrong statement that contains them could score as right. Answers in `evaluation/reports/` can be audited by hand.
- **Eval-informed fixes.** The claim checker (v2) and action extractor (v2) were fixed after reading eval failures. Their v2 numbers are therefore optimistic; v1 results are kept beside them. A fresh held-out set is needed for an unbiased estimate.

## Models and components

- **STT = whisper tiny** (the only model cached locally; larger models were not downloaded). Its error profile is far worse than `large-v3`, so the absolute WER here says little about the production default. The *relative* findings (errors concentrate on names and numbers; whole utterances are dropped in noise) are the transferable part.
- **One LLM** (`qwen2.5-coder:7b`, a code-tuned model) for correction, QA, extraction and summaries. Other models, especially larger general models or cloud APIs, will behave differently. The router's configured small models were not evaluated.
- **Diarization is a simple local baseline** (spectral statistics + agglomerative clustering). It over-segments and cannot split a segment that contains two voices. pyannote-class diarization is not integrated (it needs model licences/tokens). Speaker *names* are only ever user-assigned, and there is no voice enrolment.
- **Critical-fact detection is heuristic** (`core/factcheck/critical.py`): regexes for numbers/dates/negations and a capitalisation heuristic for names when no glossary is given. It misses lower-case names, can treat capitalised common words as names, and handles English only.
- **The claim checker is lexical, not semantic.** It requires critical tokens and content-word coverage within a two-segment window. It can reject correct paraphrases (false abstentions) and cannot detect a wrong relation built from correct words (e.g. swapping who assigned what to whom, if all names appear). An optional NLI scorer exists (`NLIScorer`) but was **not** evaluated.
- **The correction guard is conservative by design.** It blocks real fixes that change numbers (e.g. a misheard time) and only queues them for human review.
- **Cross-meeting tracking** links items by shared task words. It can miss renamed tasks and wrongly merge similar ones.

## System

- **Auth is a single shared API key**, not per-user accounts or per-meeting permissions. There is no audit log of who read which recording.
- **Stage timeouts cannot kill a running Python thread.** A timed-out call is abandoned (its result ignored) but may keep consuming CPU until it returns. Process-level isolation would be needed for hard limits.
- **Tested on SQLite only.** Lease acquisition uses a conditional UPDATE, which should be safe on PostgreSQL but was not tested there. Multi-host scratch directories and broker loss were not tested.
- **Long-recording test covered 12 minutes**, not multi-hour recordings. Memory use grows with recording length because STT segments and the diarization audio are held in memory.
- **The web UI loads fonts and the Markdown library from public CDNs.** Self-host both for offline or air-gapped deployments.
- The legacy endpoints (`/meetings/{id}/correct`, `/api/rag/action-items`) remain for compatibility. The latter is marked deprecated because its output is unverified.
- The Docker images were not rebuilt or run in this work. Everything was executed in a local Python 3.12 environment.
