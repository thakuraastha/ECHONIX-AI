# syntax=docker/dockerfile:1.6
#
# Pure WhisperX CLI image — one transcription per container.
# Built once via:  docker compose --profile whisperx-build build whisperx_cli
# Run by:          stt_service_whisperx (via Docker Engine API, per /transcribe call)
#
# Default: CPU build (matches contributor's original Dockerfile).
# For GPU, override:
#   --build-arg BASE_IMAGE=nvidia/cuda:12.2.2-cudnn8-runtime-ubuntu22.04
#   --build-arg TORCH_INDEX_URL=https://download.pytorch.org/whl/cu121
#   --build-arg STRIP_TRITON=0
ARG BASE_IMAGE=python:3.12-slim

FROM ${BASE_IMAGE}

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/root/.cache/huggingface \
    TORCH_HOME=/root/.cache/torch

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates ffmpeg git python3 python3-pip python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && (command -v pip >/dev/null || ln -sf /usr/bin/pip3 /usr/local/bin/pip) \
    && (command -v python >/dev/null || ln -sf /usr/bin/python3 /usr/local/bin/python)

ARG WHISPERX_REPO=https://github.com/JH989876525/whisperX.git
ARG WHISPERX_REF=7faff5f40f76b57edc151f509024502e9c44a84f
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
ARG STRIP_TRITON=1

RUN pip install --index-url ${TORCH_INDEX_URL} \
        "torch~=2.8.0" "torchaudio~=2.8.0" "torchvision~=0.23.0"

RUN git clone ${WHISPERX_REPO} /opt/whisperx \
 && cd /opt/whisperx \
 && git checkout ${WHISPERX_REF} \
 && if [ "${STRIP_TRITON}" = "1" ]; then sed -i '/"triton/d' pyproject.toml; fi \
 && pip install .

WORKDIR /work

ENTRYPOINT ["whisperx"]
CMD ["--help"]
