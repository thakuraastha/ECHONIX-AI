"""WhisperX backend that runs each transcription as an ephemeral Docker container.

The stt_service container does not need whisperx installed — it talks to the host
Docker daemon's HTTP API (over Unix socket) to spawn a fresh `whisperx-cli:local`
container per request, then tears it down.

Flow per /transcribe call:
    1. Copy the audio file into a per-task subdir on the shared `stt_workdir` volume.
    2. POST /containers/create   — define the task container
    3. POST /containers/{id}/start
    4. POST /containers/{id}/wait — long-polls until the container exits
    5. GET  /containers/{id}/logs — captured for diagnostics
    6. DELETE /containers/{id}
    7. Read the JSON output written by whisperx, parse to STTResult, clean up workdir.
"""

import json
import shutil
import uuid
from pathlib import Path

import httpx

from core.stt.base import BaseSTT, STTResult, TranscriptSegment
from core.exceptions import STTError


_DOCKER_API_VERSION = "v1.43"


class WhisperXDockerSTT(BaseSTT):
    """STT backed by spawning a fresh whisperx-cli container per request."""

    def __init__(
        self,
        image: str = "whisperx-cli:local",
        model: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        docker_socket: str = "/var/run/docker.sock",
        workdir_local: str = "/workdir",
        workdir_volume: str = "stt_workdir",
        workdir_remote: str = "/work",
        hf_cache_host_path: str | None = None,
        hf_cache_remote: str = "/root/.cache/huggingface",
        container_name_prefix: str = "whisperx-task",
        wait_timeout: float = 3600.0,
        default_initial_prompt: str = "",
        default_hotwords: str = "",
    ) -> None:
        self.image = image
        self.model = model
        self.device = device
        self.compute_type = compute_type
        self.docker_socket = docker_socket
        self.workdir_local = Path(workdir_local)
        self.workdir_volume = workdir_volume
        self.workdir_remote = workdir_remote
        self.hf_cache_host_path = hf_cache_host_path or None
        self.hf_cache_remote = hf_cache_remote
        self.container_name_prefix = container_name_prefix
        self.wait_timeout = wait_timeout
        self.default_initial_prompt = default_initial_prompt
        self.default_hotwords = default_hotwords

    def _new_client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.HTTPTransport(uds=self.docker_socket),
            base_url="http://docker",
            timeout=httpx.Timeout(
                connect=5.0,
                read=self.wait_timeout,
                write=30.0,
                pool=10.0,
            ),
        )

    def transcribe(
        self,
        audio_path: str,
        language: str = "en",
        hotwords: list[str] | None = None,
        initial_prompt: str | None = None,
    ) -> STTResult:
        src = Path(audio_path)
        if not src.exists():
            raise STTError(f"Audio file not found: {audio_path}")

        task_id = uuid.uuid4().hex[:12]
        task_dir = self.workdir_local / task_id
        out_dir_local = task_dir / "out"
        out_dir_local.mkdir(parents=True, exist_ok=True)

        audio_basename = src.name
        audio_local = task_dir / audio_basename
        shutil.copy(src, audio_local)

        audio_remote = f"{self.workdir_remote}/{task_id}/{audio_basename}"
        out_remote = f"{self.workdir_remote}/{task_id}/out"

        effective_hotwords = ", ".join(hotwords) if hotwords else self.default_hotwords
        effective_prompt = initial_prompt if initial_prompt is not None else self.default_initial_prompt

        cmd = [
            audio_remote,
            "--language", language,
            "--model", self.model,
            "--device", self.device,
            "--compute_type", self.compute_type,
            "--output_dir", out_remote,
            "--output_format", "json",
        ]
        if effective_hotwords:
            cmd += ["--hotwords", effective_hotwords]
        if effective_prompt:
            cmd += ["--initial_prompt", effective_prompt]

        binds = [f"{self.workdir_volume}:{self.workdir_remote}:rw"]
        if self.hf_cache_host_path:
            binds.append(f"{self.hf_cache_host_path}:{self.hf_cache_remote}:rw")

        container_name = f"{self.container_name_prefix}-{task_id}"
        create_body = {
            "Image": self.image,
            "Cmd": cmd,
            "HostConfig": {"Binds": binds, "AutoRemove": False},
            "Labels": {
                "io.echonix_ai.role": "whisperx-task",
                "io.echonix_ai.task_id": task_id,
            },
        }

        container_id = None
        logs_text = ""
        try:
            with self._new_client() as cli:
                container_id = _create_container(cli, container_name, create_body)
                _start_container(cli, container_id)
                exit_code = _wait_container(cli, container_id)
                logs_text = _fetch_logs(cli, container_id)
                if exit_code != 0:
                    raise STTError(
                        f"whisperx container {container_name} exited {exit_code}: "
                        f"{logs_text[-2000:]}"
                    )

            json_files = list(out_dir_local.glob("*.json"))
            if not json_files:
                raise STTError(
                    f"whisperx produced no JSON output in {out_dir_local}; "
                    f"logs tail: {logs_text[-500:]}"
                )
            try:
                data = json.loads(json_files[0].read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                raise STTError(f"Failed to parse whisperx JSON output: {e}") from e

            return _parse_whisperx_json(data, fallback_language=language)
        finally:
            if container_id:
                try:
                    with self._new_client() as cli:
                        cli.delete(
                            f"/{_DOCKER_API_VERSION}/containers/{container_id}",
                            params={"force": "true", "v": "1"},
                        )
                except Exception:
                    pass
            shutil.rmtree(task_dir, ignore_errors=True)

    @classmethod
    def from_settings(cls) -> "WhisperXDockerSTT":
        from core.config import settings
        return cls(
            image=settings.whisperx_image,
            model=settings.stt_model,
            device=settings.stt_device,
            compute_type=settings.stt_compute_type,
            docker_socket=settings.docker_socket,
            workdir_local=settings.whisperx_workdir_local,
            workdir_volume=settings.whisperx_workdir_volume,
            workdir_remote=settings.whisperx_workdir_remote,
            hf_cache_host_path=settings.hf_cache_host_path or None,
            container_name_prefix=settings.whisperx_container_name_prefix,
            wait_timeout=settings.whisperx_wait_timeout,
            default_initial_prompt=settings.stt_initial_prompt,
            default_hotwords=settings.stt_hotwords,
        )


# ── Docker Engine API helpers ─────────────────────────────────────────────

def _create_container(cli: httpx.Client, name: str, body: dict) -> str:
    r = cli.post(
        f"/{_DOCKER_API_VERSION}/containers/create",
        params={"name": name},
        json=body,
    )
    if r.status_code >= 400:
        raise STTError(f"docker create failed ({r.status_code}): {r.text[:1000]}")
    return r.json()["Id"]


def _start_container(cli: httpx.Client, container_id: str) -> None:
    r = cli.post(f"/{_DOCKER_API_VERSION}/containers/{container_id}/start")
    if r.status_code >= 400 and r.status_code != 304:  # 304 = already started
        raise STTError(f"docker start failed ({r.status_code}): {r.text[:1000]}")


def _wait_container(cli: httpx.Client, container_id: str) -> int:
    r = cli.post(f"/{_DOCKER_API_VERSION}/containers/{container_id}/wait")
    if r.status_code >= 400:
        raise STTError(f"docker wait failed ({r.status_code}): {r.text[:1000]}")
    return int(r.json().get("StatusCode", -1))


def _fetch_logs(cli: httpx.Client, container_id: str) -> str:
    r = cli.get(
        f"/{_DOCKER_API_VERSION}/containers/{container_id}/logs",
        params={"stdout": "1", "stderr": "1", "tail": "500"},
    )
    if r.status_code >= 400:
        return ""
    return _strip_docker_log_framing(r.content).decode("utf-8", errors="replace")


def _strip_docker_log_framing(data: bytes) -> bytes:
    """Strip the 8-byte multiplex header from each chunk of Docker log stream.

    When a container is created with Tty=false (our default), the logs endpoint
    returns chunks prefixed with: [u8 stream][3 bytes padding][u32 big-endian size]
    followed by `size` bytes of payload.
    """
    out = bytearray()
    i = 0
    n = len(data)
    while i + 8 <= n:
        size = int.from_bytes(data[i + 4:i + 8], "big")
        i += 8
        if i + size > n:
            break
        out.extend(data[i:i + size])
        i += size
    if not out and data:
        # No framing detected (Tty=true was set, or unexpected format) — return as-is
        return data
    return bytes(out)


def _parse_whisperx_json(data: dict, fallback_language: str = "en") -> STTResult:
    raw_segments = data.get("segments", []) or []
    segments: list[TranscriptSegment] = []
    text_parts: list[str] = []

    for seg in raw_segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg.get("start", 0.0) or 0.0)
        end = float(seg.get("end", start) or start)
        segments.append(TranscriptSegment(start=start, end=end, text=text, confidence=0.0))
        text_parts.append(text)

    duration = segments[-1].end if segments else float(data.get("duration", 0.0) or 0.0)
    return STTResult(
        text=" ".join(text_parts),
        segments=segments,
        language=data.get("language") or fallback_language,
        duration_seconds=duration,
    )
