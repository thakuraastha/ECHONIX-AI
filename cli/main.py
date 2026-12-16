"""
ECHONIX AI CLI — file-based, no database.

All commands read/write local files and call external services via HTTP.
STT and LLM endpoints are specified by the user at runtime.
"""
import typer
import httpx
from pathlib import Path
from rich.console import Console
from rich import print as rprint

app = typer.Typer(name="echonix-ai", help="ECHONIX AI meeting intelligence CLI", add_completion=False)
console = Console()


def _make_llm(llm_url: str, model: str, api_key: str):
    from core.llm.litellm_client import LiteLLMClient
    return LiteLLMClient(model=model, api_key=api_key, api_base=llm_url)


def _write_output(content: str, output: Path | None) -> None:
    if output:
        output.write_text(content, encoding="utf-8")
        console.print(f"[green]Saved to:[/green] {output}")
    else:
        console.print(content)


# ── transcribe ─────────────────────────────────────────────────────────────

@app.command()
def transcribe(
    audio_file: Path = typer.Argument(..., help="Audio file to transcribe", exists=True),
    stt_url: str = typer.Option(..., "--stt-url", help="STT service URL, e.g. http://localhost:8080"),
    language: str = typer.Option("en", "--language", "-l", help="Audio language (en / zh)"),
    output: Path = typer.Option(None, "--output", "-o", help="Output transcript file (default: stdout)"),
):
    """Transcribe an audio file via STT service."""
    console.print(f"[cyan]Sending to STT service: {stt_url}[/cyan]")
    timeout = httpx.Timeout(connect=10.0, write=120.0, read=7200.0, pool=10.0)
    with console.status("[bold green]Transcribing..."):
        with open(audio_file, "rb") as f:
            resp = httpx.post(
                f"{stt_url.rstrip('/')}/transcribe",
                files={"audio": (audio_file.name, f, "audio/mpeg")},
                data={"language": language},
                timeout=timeout,
            )
    if resp.status_code != 200:
        console.print(f"[red]STT error {resp.status_code}: {resp.text}[/red]")
        raise typer.Exit(1)

    data = resp.json()
    console.print(f"[green]Done[/green] — {data['duration_seconds']:.1f}s · language: {data['language']}")
    _write_output(data["text"], output)


# ── correct ────────────────────────────────────────────────────────────────

@app.command()
def correct(
    transcript_file: Path = typer.Argument(..., help="Transcript text file to correct", exists=True),
    llm_url: str = typer.Option(..., "--llm-url", help="LLM base URL, e.g. http://localhost:8002/v1"),
    model: str = typer.Option(..., "--model", help="Model name, e.g. openai/Qwen/Qwen3-4B"),
    api_key: str = typer.Option("no-key", "--api-key", help="LLM API key (use 'no-key' for local servers)"),
    terms: str = typer.Option(None, "--terms", help="Inline corrections: 'mistake=correction,foo=bar'"),
    dict_file: Path = typer.Option(None, "--dict", "-d", help="CSV or JSON dictionary file", exists=True),
    output: Path = typer.Option(None, "--output", "-o", help="Output file (default: stdout)"),
):
    """Correct a transcript using LLM + optional dictionary."""
    from core.correction.dictionary import CorrectionDictionary
    from core.correction.corrector import TranscriptCorrector

    text = transcript_file.read_text(encoding="utf-8")
    dictionary = CorrectionDictionary()

    if dict_file:
        if dict_file.suffix.lower() == ".json":
            dictionary.load_json(dict_file)
        else:
            dictionary.load_csv(dict_file)
        console.print(f"[dim]Loaded {len(dictionary)} entries from {dict_file.name}[/dim]")

    if terms:
        for pair in terms.split(","):
            if "=" in pair:
                wrong, correct_term = pair.split("=", 1)
                dictionary.add(wrong.strip(), correct_term.strip())
        console.print(f"[dim]Total dictionary entries: {len(dictionary)}[/dim]")

    llm = _make_llm(llm_url, model, api_key)
    corrector = TranscriptCorrector(llm=llm, dictionary=dictionary)

    with console.status("[bold green]Correcting..."):
        result = corrector.correct(text)

    console.print("[green]Correction complete[/green]")
    _write_output(result, output)


# ── summarize ──────────────────────────────────────────────────────────────

@app.command()
def summarize(
    transcript_file: Path = typer.Argument(..., help="Transcript file to summarize", exists=True),
    llm_url: str = typer.Option(..., "--llm-url", help="LLM base URL, e.g. http://localhost:8002/v1"),
    model: str = typer.Option(..., "--model", help="Model name, e.g. openai/Qwen/Qwen3-4B"),
    api_key: str = typer.Option("no-key", "--api-key", help="LLM API key"),
    scene: str = typer.Option("general", "--scene", "-s", help="Builtin scene: general|weekly_standup|project_review|client_interview"),
    prompt_file: Path = typer.Option(None, "--prompt-file", "-p", help="Path to custom system prompt .txt file"),
    date: str = typer.Option(None, "--date", help="Meeting date YYYY-MM-DD (default: today)"),
    participants: str = typer.Option(None, "--participants", help="Comma-separated participant names"),
    topics: str = typer.Option(None, "--topics", help="Comma-separated topics"),
    output: Path = typer.Option(None, "--output", "-o", help="Output file (default: stdout)"),
):
    """Generate a meeting summary from a transcript file."""
    from datetime import date as date_type
    from core.summary.templates import get_template, MeetingContext
    from core.summary.summarizer import MeetingSummarizer

    text = transcript_file.read_text(encoding="utf-8")

    meeting_date = date if date else date_type.today().strftime("%Y-%m-%d")
    participant_list = [p.strip() for p in participants.split(",")] if participants else []
    topic_list = [t.strip() for t in topics.split(",")] if topics else []

    ctx = MeetingContext(
        date=meeting_date,
        meeting_type=scene,
        participants=participant_list,
        topics=topic_list,
    )

    try:
        template = get_template(scene)
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)

    custom_system_prompt = None
    if prompt_file:
        if not prompt_file.exists():
            console.print(f"[red]Prompt file not found: {prompt_file}[/red]")
            raise typer.Exit(1)
        custom_system_prompt = prompt_file.read_text(encoding="utf-8").strip()
        console.print(f"[dim]Using custom prompt from: {prompt_file.name}[/dim]")

    llm = _make_llm(llm_url, model, api_key)
    summarizer = MeetingSummarizer(llm=llm)

    with console.status("[bold green]Generating summary..."):
        content = summarizer.summarize(text, template, ctx, system_prompt=custom_system_prompt)

    console.print("[green]Summary complete[/green]")
    _write_output(content, output)


# ── aggregate ──────────────────────────────────────────────────────────────

@app.command()
def aggregate(
    summary_files: list[Path] = typer.Argument(..., help="Summary markdown files to aggregate"),
    llm_url: str = typer.Option(..., "--llm-url", help="LLM base URL, e.g. http://localhost:8002/v1"),
    model: str = typer.Option(..., "--model", help="Model name, e.g. openai/Qwen/Qwen3-4B"),
    api_key: str = typer.Option("no-key", "--api-key", help="LLM API key"),
    labels: str = typer.Option(None, "--labels", help="Comma-separated labels for each summary file"),
    output: Path = typer.Option(None, "--output", "-o", help="Output file (default: stdout)"),
):
    """Aggregate multiple meeting summaries into a cross-meeting report."""
    from core.aggregation.aggregator import MeetingAggregator

    if len(summary_files) < 2:
        console.print("[red]At least 2 summary files required.[/red]")
        raise typer.Exit(1)

    summaries_text = []
    for f in summary_files:
        if not f.exists():
            console.print(f"[red]File not found: {f}[/red]")
            raise typer.Exit(1)
        summaries_text.append(f.read_text(encoding="utf-8"))
        console.print(f"[dim]Loaded: {f.name}[/dim]")

    label_list = [l.strip() for l in labels.split(",")] if labels else [f.stem for f in summary_files]

    llm = _make_llm(llm_url, model, api_key)
    aggregator = MeetingAggregator(llm=llm)

    with console.status("[bold green]Aggregating..."):
        result = aggregator.aggregate(summaries_text, meeting_ids=[], meeting_labels=label_list)

    console.print("[green]Aggregation complete[/green]")
    _write_output(result.content, output)


# ── prompts ────────────────────────────────────────────────────────────────

@app.command("prompts")
def list_prompts():
    """List available built-in prompt scenes."""
    from core.summary.templates import BUILTIN_TEMPLATES
    from rich.table import Table

    table = Table(title="Built-in Scenes")
    table.add_column("Scene", style="cyan")
    table.add_column("Name")
    for scene, t in BUILTIN_TEMPLATES.items():
        table.add_row(scene, t.name)
    console.print(table)
    console.print("\n[dim]Use --scene <scene> or --prompt-file <path> in the summarize command[/dim]")


# ── process (recoverable local pipeline) ───────────────────────────────────

@app.command()
def process(
    audio: Path = typer.Argument(..., exists=True, readable=True, help="Recording to process"),
    title: str = typer.Option(..., help="Meeting title"),
    date: str = typer.Option(..., help="Meeting date YYYY-MM-DD"),
    stt_model: str = typer.Option("tiny", help="Local faster-whisper model size"),
    diarize: bool = typer.Option(True, help="Run local speaker diarization"),
    llm_correction: bool = typer.Option(False, help="Guarded LLM correction (uses LLM_* settings)"),
    summary: bool = typer.Option(False, help="Generate a summary (uses LLM_* settings)"),
    index: bool = typer.Option(True, help="Index into the RAG store"),
    terms: list[str] = typer.Option([], "--term", help="Glossary fix 'wrong=correct' (repeatable)"),
):
    """Run the persistent, resumable pipeline in-process (no Docker/Celery needed).

    Uses DATABASE_URL / LOCAL_STORAGE_PATH / CHROMA_PATH from the environment.
    Re-running with the same file and options resumes or returns the existing job.
    """
    import hashlib
    import uuid
    from datetime import datetime
    from core.config import settings
    from core.database import SessionLocal, init_db, run_migrations
    from core.jobs.runner import JobRunner
    from core.jobs.stages import PipelineServices, build_stages
    from core.models.meeting import Meeting
    from core.storage import get_storage
    from core.stt.faster_whisper_client import FasterWhisperSTT

    init_db()
    run_migrations()
    data = audio.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    meeting_id = uuid.uuid5(uuid.NAMESPACE_URL, f"cli:{title}:{date}")
    storage = get_storage()
    with SessionLocal() as session:
        if not session.get(Meeting, meeting_id):
            session.add(Meeting(id=meeting_id, title=title, date=datetime.strptime(date, "%Y-%m-%d")))
            session.commit()
    audio_ref = f"meetings/{meeting_id}/audio/{digest[:16]}{audio.suffix.lower()}"
    if not storage.exists(audio_ref):
        storage.upload(audio_ref, data)

    def diarizer(path, spans):
        from core.stt.diarization import diarize_segments, load_audio
        return diarize_segments(load_audio(path), spans, threshold=settings.diarization_threshold).labels

    def rag():
        from core.rag.rag_pipeline import RAGPipeline
        return RAGPipeline()

    from core.llm.litellm_client import LiteLLMClient
    services = PipelineServices(SessionLocal, storage, lambda: FasterWhisperSTT(stt_model, settings.stt_device, "int8"),
                                llm_factory=LiteLLMClient.from_settings, rag_factory=rag if index else None,
                                diarize=diarizer)
    runner = JobRunner(SessionLocal, build_stages(services), lease_seconds=settings.job_lease_seconds)
    runner.recover_stale()
    config = {"diarize": diarize, "llm_correction": llm_correction, "summary": summary, "index": index,
              "terms": dict(t.split("=", 1) for t in terms if "=" in t), "language": "en"}
    job, created = runner.submit(str(meeting_id), audio_ref, digest, config)
    console.print(f"{'Created' if created else 'Existing'} job [cyan]{job['id']}[/cyan] for meeting {meeting_id}")
    result = runner.run(job["id"])
    for name in [spec.name for spec in runner.stages]:
        stage = result["stages"].get(name, {})
        colour = {"done": "green", "skipped": "dim", "failed": "red"}.get(stage.get("status"), "yellow")
        console.print(f"  [{colour}]{stage.get('status'):8s}[/{colour}] {name} {stage.get('error') or ''}")
    console.print(f"Job status: [bold]{result['status']}[/bold]")
    if result["status"] in ("failed", "partial"):
        raise typer.Exit(code=1 if result["status"] == "failed" else 0)


# ── purge (retention) ──────────────────────────────────────────────────────

@app.command()
def purge(
    older_than_days: int = typer.Option(None, help="Delete meetings created more than N days ago "
                                                   "(defaults to RETENTION_DAYS)"),
    dry_run: bool = typer.Option(True, "--dry-run/--execute", help="List what would be deleted (default)"),
):
    """Apply the retention policy: delete old meetings and everything derived from them.

    Removes audio, every transcript version, correction history, summaries, jobs,
    action items and vector-index entries, plus upload sessions abandoned for 24 hours.
    """
    import json as _json
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import delete
    from core.config import settings
    from core.database import SessionLocal, init_db
    from core.models import ActionItemRecord, Meeting, ProcessingJob, Summary, Task, Transcript
    from core.storage import get_storage

    days = older_than_days if older_than_days is not None else settings.retention_days
    if not days or days <= 0:
        console.print("[yellow]No retention period configured (RETENTION_DAYS=0); nothing to do.[/yellow]")
        raise typer.Exit(0)
    init_db()
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    storage = get_storage()
    with SessionLocal() as session:
        old = session.query(Meeting).filter(Meeting.created_at < cutoff).all()
        console.print(f"{len(old)} meeting(s) created before {cutoff:%Y-%m-%d} "
                      f"{'would be' if dry_run else 'will be'} deleted")
        for meeting in old:
            console.print(f"  {meeting.id}  {meeting.created_at:%Y-%m-%d}")   # ids only, never titles/content
            if dry_run:
                continue
            mid = meeting.id
            if hasattr(storage, "delete_prefix"):
                storage.delete_prefix(f"meetings/{mid}")
            for model in (Summary, Task, Transcript, ProcessingJob, ActionItemRecord):
                session.execute(delete(model).where(model.meeting_id == mid))
            session.delete(meeting)
            try:
                from core.rag.indexing import delete_meeting_index_safely
                delete_meeting_index_safely(str(mid))
            except Exception:
                pass
        if not dry_run:
            session.commit()
    uploads = getattr(storage, "base", None)
    if uploads is not None and (uploads / "uploads").exists():
        stale = [d for d in (uploads / "uploads").iterdir()
                 if d.is_dir() and datetime.now(timezone.utc).timestamp() - d.stat().st_mtime > 86400
                 and not _json.loads((d / "meta.json").read_text()).get("complete", False)]
        console.print(f"{len(stale)} abandoned upload session(s)")
        if not dry_run:
            for d in stale:
                storage.delete_prefix(f"uploads/{d.name}")
    if dry_run:
        console.print("[dim]Dry run. Re-run with --execute to delete.[/dim]")


if __name__ == "__main__":
    app()
