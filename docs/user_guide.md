# User Guide

ECHONIX AI turns meeting audio, YouTube videos, or pasted text into transcripts, corrected records, structured summaries, action items, and cross-meeting reports. The complete web interface is in English.

## 1. Open the application

Open `http://localhost:8000` for the default Docker setup, or the local address printed by the development server.

The navigation includes:

| Page | Purpose |
| --- | --- |
| **Meetings** | Create meetings, add audio or transcripts, correct text, and generate summaries |
| **RAG Chat** | Ask grounded questions across selected meetings |
| **Action Items** | Extract tasks, proposed owners, and due dates |
| **Benchmarks** | Review RAG retrieval and answer-quality measurements |
| **Prompts** | Manage built-in and custom summary templates |
| **Aggregations** | Combine several meeting summaries into one report |
| **Settings** | Inspect and override STT and LLM service settings |

## 2. Create a meeting

On **Meetings**, select **+ New** and enter:

- **Title** (optional). If omitted, the app uses the meeting date.
- **Date** (optional). The default is today.
- **Language**. English is selected by default; Mandarin Chinese remains available for multilingual recordings.

Select **Create**. The meeting opens with Audio, Transcript, Summary, and Tasks tabs.

## 3. Add source material

### Upload audio

1. Open the **Audio** tab.
2. Select **Upload Audio**.
3. Choose an audio file such as MP3, M4A, or WAV.
4. Select the spoken language.
5. Select **Upload and Transcribe**.

The task moves through `pending`, `running`, and `done`. Processing time depends on audio length, hardware, and model size.

When WhisperX is enabled, two optional fields appear:

| Field | Purpose | Example |
| --- | --- | --- |
| **Hotwords** | Comma-separated proper nouns and domain terms that should receive recognition bias | `eXmp-q911, DQE, Ubuntu` |
| **Initial Prompt** | A short description of the recording context | `This is an English engineering project meeting.` |

### Paste an existing transcript

Select **Enter Transcript**, paste the text, choose the language, and select **Save Transcript**. This skips speech recognition and lets you move directly to correction and summarization.

### Import a YouTube video

Select **YouTube Video**, paste a direct public video URL, choose the spoken language, and select **Import and Transcribe**. ECHONIX AI downloads only the audio stream and sends it through the same transcription, correction, summary, action-item, and RAG workflow as a meeting recording.

Only one video can be imported at a time. Playlists, channels, live streams, videos longer than six hours, private videos, and audio downloads larger than 500 MB are rejected.

## 4. Correct a transcript

Open **Transcript**. The original transcript appears first, followed by the corrected version.

Select **Correct Again** to run LLM-assisted correction. Add important terms one per line using `incorrect=correct`, for example:

```text
queue-in=Qwen
hugging face=Hugging Face
oh llama=Ollama
```

The correction pipeline applies exact glossary substitutions first, then uses the LLM to improve recognition errors and punctuation without changing meaning.

Select **Edit Manually** if you need to make a direct correction. Transcript correction is optional; summaries can use the original transcript.

## 5. Generate a summary

Open **Summary** and configure:

1. **Transcript Source**: corrected or original.
2. **Prompt**: Weekly Standup, Project Review, Customer Interview, General Meeting, or a custom prompt.
3. **Roles and Context**: optional Markdown describing participants, responsibilities, or background.

Select **Generate Summary**. Completed summaries appear in **Summary History**, where they can be expanded, downloaded as Markdown, or deleted.

## 6. Ask questions with RAG Chat

1. Open **RAG Chat**.
2. Select one or more meetings, or choose all meetings.
3. Enter a question about decisions, risks, follow-ups, dates, or technical details.
4. Submit the question.

Answers include citations to retrieved transcript passages. If a meeting has not been indexed, use the indexing control shown in the knowledge workspace.

## 7. Review action items

Open **Action Items**, choose a meeting, and run extraction. The result identifies explicit tasks, proposed owners, due dates, and supporting evidence. Review inferred owners before treating them as assignments.

## 8. Create a cross-meeting report

1. Open **Aggregations**.
2. Select at least two meetings.
3. Choose the default cross-meeting prompt or a custom prompt.
4. Add optional project context.
5. Select **Start Aggregation**.

Completed reports remain available on the page and can be downloaded as Markdown.

## 9. Manage prompt templates

Open **Prompts** to inspect the English built-in templates. Select **+ New Custom Prompt** to add a template with a name and system prompt. Custom templates can be edited or deleted; built-in templates are read-only.

For reliable results, explicitly request English output, define the required headings, state any ownership rules, and tell the model not to invent facts.

## 10. Configure services

Most users can keep the server defaults. Use **Settings** to override:

- STT service URL
- LLM base URL
- LLM model and API key
- Temperature, Top P, and maximum tokens

Select **Test** before saving a URL. Clear a field to return to the server default. Browser overrides are stored in local storage and affect only that browser profile.

## 11. Troubleshooting

### Transcription is slow

CPU transcription can take a substantial fraction of the recording length. GPU processing is much faster. The first run can also download a model.

### The transcript repeats words

Long silence or low-quality audio can cause recognition loops. Provide a specific initial prompt, add domain hotwords, trim long silence, and retry.

### Summary quality is weak

Correct the transcript first, choose a prompt that matches the meeting type, and add roles or project context.

### A task failed

Open **Tasks** to read the error. Common causes include an unreachable STT service, an invalid LLM URL or API key, an unavailable model, or a damaged audio file.

### Deleting a meeting

Deleting a meeting also deletes its associated audio references, transcripts, summaries, and task history. This cannot be undone through the interface.
