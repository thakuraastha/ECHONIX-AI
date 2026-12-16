from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM
    llm_provider: str = "openai"
    llm_model: str = "gpt-4o"
    llm_api_key: str = ""
    llm_base_url: str = ""

    # STT
    stt_backend: str = "faster_whisper"  # "faster_whisper" | "whisperx"
    stt_model: str = "large-v3"
    stt_device: str = "cpu"
    stt_compute_type: str = "int8"
    stt_workers: int = 1  # number of concurrent model instances / subprocesses

    # STT decoding defaults (per-request override possible)
    stt_initial_prompt: str = ""
    stt_hotwords: str = ""   # comma-separated, used as default for whisperx

    # WhisperX-via-Docker settings (only used when stt_backend == "whisperx")
    whisperx_image: str = "whisperx-cli:local"
    docker_socket: str = "/var/run/docker.sock"
    whisperx_workdir_local: str = "/workdir"       # path inside stt_service container
    whisperx_workdir_volume: str = "stt_workdir"   # docker volume name (shared with task containers)
    whisperx_workdir_remote: str = "/work"         # path inside spawned task containers
    hf_cache_host_path: str = ""                   # host path; empty disables HF cache bind for tasks
    whisperx_container_name_prefix: str = "whisperx-task"
    whisperx_wait_timeout: float = 3600.0          # seconds — daemon /wait long-poll cap

    # Service URLs (used when running in Docker; services call each other)
    stt_service_url: str = "http://localhost:8080"
    llm_proxy_url: str = "http://localhost:8001"

    # STT HTTP timeout (seconds): read timeout should be long for CPU transcription
    stt_connect_timeout: float = 10.0
    stt_write_timeout: float = 120.0   # audio upload
    stt_read_timeout: float = 7200.0   # transcription result (up to 2hr)

    # Storage
    local_storage_path: str = "./data/storage"

    # Database
    database_url: str = "sqlite:///./data/echonix_ai.db"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Retrieval-augmented generation
    chroma_path: str = "./data/chromadb"
    chroma_collection: str = "meeting_knowledge"
    embedding_model: str = "all-MiniLM-L6-v2"
    embedding_batch_size: int = 32
    chunk_size: int = 600
    chunk_overlap: int = 80
    dense_top_k: int = 5
    sparse_top_k: int = 5
    final_top_k: int = 5
    rag_max_question_chars: int = 4000
    rag_max_upload_mb: int = 25

    ollama_base_url: str = "http://localhost:11434"
    model_simple: str = "qwen2.5:1.5b"
    model_medium: str = "llama3.2:3b"
    model_complex: str = "phi3:mini"
    ollama_timeout_seconds: float = 120.0
    enable_grounding: bool = True
    enable_guardrails: bool = True

    # Access control & data handling (see docs/research/DATA_PRIVACY.md)
    api_key: str = ""                 # when set, every API and storage request must present it
    cors_origins: str = "*"           # comma-separated; restrict in production
    retention_days: int = 0           # 0 = keep until deleted; >0 enables `echonix-ai purge`
    upload_max_mb: int = 2048
    upload_chunk_max_mb: int = 64

    # Reliable pipeline (see docs/research/WORKER_RECOVERY.md)
    job_lease_seconds: float = 120.0
    diarization_enabled: bool = True
    diarization_threshold: float = 0.5
    llm_correction_guard: bool = True


settings = Settings()
