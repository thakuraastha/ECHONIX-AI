"""Small, fully local speaker diarization over STT segments.

This is a *baseline*: each STT segment is embedded with log-mel spectral
statistics and the embeddings are grouped with agglomerative clustering on
cosine distance.  It assigns anonymous labels (``SPEAKER_00`` …) and never
names.  It cannot split a segment that contains two voices, so overlapping
speech and very short interjections are attributed to one speaker.  It is far
weaker than neural diarization (e.g. pyannote) on real recordings; see
LIMITATIONS.md.  Its value is that it is deterministic, local and measurable.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 16_000


def load_audio(path: str, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Decode any ffmpeg-readable file to mono float32."""
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "-"],
        capture_output=True, check=True,
    )
    return np.frombuffer(proc.stdout, dtype=np.float32)


def _mel_filterbank(n_mels: int, n_fft: int, sr: int) -> np.ndarray:
    def hz_to_mel(f):
        return 2595 * np.log10(1 + f / 700)

    def mel_to_hz(m):
        return 700 * (10 ** (m / 2595) - 1)

    mels = np.linspace(hz_to_mel(60), hz_to_mel(sr / 2 - 200), n_mels + 2)
    bins = np.floor((n_fft + 1) * mel_to_hz(mels) / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1))
    for i in range(1, n_mels + 1):
        left, centre, right = bins[i - 1], bins[i], bins[i + 1]
        for k in range(left, centre):
            fb[i - 1, k] = (k - left) / max(1, centre - left)
        for k in range(centre, right):
            fb[i - 1, k] = (right - k) / max(1, right - centre)
    return fb


def segment_embedding(audio: np.ndarray, start: float, end: float, sr: int = SAMPLE_RATE,
                      n_mels: int = 40, n_fft: int = 512, hop: int = 160) -> np.ndarray | None:
    clip = audio[int(max(0, start) * sr):int(max(start, end) * sr)]
    if clip.size < n_fft * 2:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(clip, n_fft)[::hop] * np.hanning(n_fft)
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    energy = power.sum(axis=1)
    voiced = energy > np.percentile(energy, 30)       # drop silent frames
    if voiced.sum() < 5:
        return None
    logmel = np.log(power[voiced] @ _mel_filterbank(n_mels, n_fft, sr).T + 1e-8)
    # Cepstral-mean features: DCT of the mean log-mel gives a robust timbre summary.
    dct = np.cos(np.pi / n_mels * (np.arange(n_mels) + 0.5)[None, :] * np.arange(1, 21)[:, None])
    ceps = logmel @ dct.T
    return np.concatenate([ceps.mean(axis=0), ceps.std(axis=0)])


@dataclass
class DiarizationResult:
    labels: list[str]          # one label per input segment (UNKNOWN when too short)
    n_speakers: int


def diarize_segments(audio: np.ndarray, segments: list[tuple[float, float]],
                     threshold: float = 0.35, max_speakers: int = 8) -> DiarizationResult:
    embeddings, index = [], []
    for i, (start, end) in enumerate(segments):
        emb = segment_embedding(audio, start, end)
        if emb is not None:
            embeddings.append(emb)
            index.append(i)
    labels = ["UNKNOWN"] * len(segments)
    if not embeddings:
        return DiarizationResult(labels, 0)
    x = np.vstack(embeddings)
    x = (x - x.mean(axis=0)) / (x.std(axis=0) + 1e-6)
    x = x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-9)
    clusters = [[i] for i in range(len(x))]
    centroids = [x[i].copy() for i in range(len(x))]

    def dist(a, b):
        return 1 - float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))

    while len(clusters) > 1:
        best, pair = 1e9, None
        for a in range(len(clusters)):
            for b in range(a + 1, len(clusters)):
                d = dist(centroids[a], centroids[b])
                if d < best:
                    best, pair = d, (a, b)
        if best > threshold and len(clusters) <= max_speakers:
            break
        a, b = pair
        clusters[a] += clusters[b]
        centroids[a] = x[clusters[a]].mean(axis=0)
        del clusters[b], centroids[b]
    # Number speakers by first appearance so labels are stable.
    order = sorted(range(len(clusters)), key=lambda c: min(clusters[c]))
    for speaker_no, c in enumerate(order):
        for member in clusters[c]:
            labels[index[member]] = f"SPEAKER_{speaker_no:02d}"
    return DiarizationResult(labels, len(clusters))
