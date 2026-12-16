"""Synthesise the evaluation recordings and their time-aligned reference transcripts.

For every utterance in ``recordings/meetings.json`` this renders speech with
the macOS ``say`` command, trims leading/trailing silence, places the clip on a
timeline (with optional overlap to simulate interruptions), mixes in seeded
noise at a target SNR and writes a 16 kHz mono WAV.

Reference timestamps are measured from the rendered audio itself (the voiced
region of each clip), so they are exact by construction rather than annotated
by hand.  The reference *text* is the script the voice was asked to read; see
TRANSCRIPTION_EVALUATION.md for how that differs from a human-verified
transcript.

Usage:
    python evaluation/datasets/build_audio.py            # all recordings
    python evaluation/datasets/build_audio.py --long     # also build the long concatenation
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SPEC = Path(__file__).resolve().parent / "recordings" / "meetings.json"
REF_DIR = Path(__file__).resolve().parent / "references"
AUDIO_DIR = ROOT / "data" / "eval_audio"
SR = 16_000
GAP_S = 0.35


def render(text: str, voice: str, rate: int, workdir: Path) -> np.ndarray:
    aiff = workdir / "clip.aiff"
    subprocess.run(["say", "-v", voice, "-r", str(rate), "-o", str(aiff), text], check=True)
    proc = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(aiff), "-ac", "1", "-ar", str(SR),
                           "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def trim(clip: np.ndarray, threshold: float = 0.01, frame: int = 160) -> np.ndarray:
    energy = np.sqrt(np.convolve(clip ** 2, np.ones(frame) / frame, mode="same"))
    voiced = np.where(energy > threshold)[0]
    if voiced.size == 0:
        return clip
    return clip[max(0, voiced[0] - frame):min(len(clip), voiced[-1] + frame)]


def noise(kind: str, n: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(n)
    if kind == "white":
        out = white
    elif kind == "brown":
        out = np.cumsum(white)
        out -= np.convolve(out, np.ones(SR) / SR, mode="same")   # remove drift
    else:  # pink via 1/f spectral shaping
        spectrum = np.fft.rfft(white)
        freqs = np.fft.rfftfreq(n, 1 / SR)
        spectrum[1:] /= np.sqrt(freqs[1:])
        out = np.fft.irfft(spectrum, n)
    return (out / (np.std(out) + 1e-9)).astype(np.float32)


def write_wav(path: Path, audio: np.ndarray) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SR)
        handle.writeframes(pcm.tobytes())


def build_recording(rec: dict, voices: dict, workdir: Path) -> dict:
    placed, cursor = [], 0.0
    for utt in rec["utterances"]:
        clip = trim(render(utt["text"], voices[utt["speaker"]], rec.get("rate", 175), workdir))
        start = max(0.0, cursor - float(utt.get("overlap_s", 0.0))) if placed else 0.5
        placed.append((utt, start, clip))
        cursor = start + len(clip) / SR + GAP_S
    total = int((cursor + 0.5) * SR)
    mix = np.zeros(total, dtype=np.float32)
    for _, start, clip in placed:
        i = int(start * SR)
        mix[i:i + len(clip)] += clip
    speech_rms = float(np.sqrt(np.mean(mix[mix != 0] ** 2)))
    if rec.get("noise"):
        seed = int(hashlib.sha256(rec["id"].encode()).hexdigest()[:8], 16)
        scale = speech_rms / (10 ** (rec["noise"]["snr_db"] / 20))
        mix += noise(rec["noise"]["type"], total, seed) * scale
    peak = float(np.max(np.abs(mix)))
    if peak > 0.95:
        mix *= 0.95 / peak
    path = AUDIO_DIR / f"{rec['id']}.wav"
    write_wav(path, mix)
    return {
        "recording_id": rec["id"], "title": rec["title"], "date": rec["date"], "split": rec["split"],
        "audio_path": str(path.relative_to(ROOT)),
        "audio_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "duration_seconds": round(total / SR, 3), "noise": rec.get("noise"), "speech_rate_wpm": rec.get("rate", 175),
        "generator": {"tool": "macOS say", "os": platform.mac_ver()[0], "sample_rate": SR, "gap_s": GAP_S},
        "verification": "script-derived: text is the TTS input script; timings measured from rendered audio; "
                        "not yet human-listened",
        "utterances": [
            {"id": u["id"], "speaker": u["speaker"], "voice": voices[u["speaker"]], "text": u["text"],
             "start": round(s, 3), "end": round(s + len(c) / SR, 3), "overlap_s": u.get("overlap_s", 0.0)}
            for u, s, c in placed
        ],
    }


def build_long(refs: list[dict], silence_s: float = 2.0) -> dict:
    """Concatenate every eval recording into one long file for reliability tests."""
    parts, utterances, offset = [], [], 0.0
    for ref in refs:
        with wave.open(str(ROOT / ref["audio_path"])) as handle:
            audio = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)
        parts += [audio, np.zeros(int(silence_s * SR), dtype=np.int16)]
        for u in ref["utterances"]:
            utterances.append({**u, "id": f"{ref['recording_id']}-{u['id']}", "start": round(u["start"] + offset, 3),
                               "end": round(u["end"] + offset, 3)})
        offset += len(audio) / SR + silence_s
    path = AUDIO_DIR / "long01.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SR)
        handle.writeframes(np.concatenate(parts).tobytes())
    return {"recording_id": "long01", "title": "All evaluation meetings concatenated", "date": refs[-1]["date"],
            "split": "reliability", "audio_path": str(path.relative_to(ROOT)),
            "audio_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "duration_seconds": round(offset, 3),
            "source_recordings": [r["recording_id"] for r in refs], "utterances": utterances,
            "verification": "derived from the eval references by time offset"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--long", action="store_true")
    args = parser.parse_args()
    spec = json.loads(SPEC.read_text())
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    REF_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for rec in spec["recordings"]:
            if args.only and rec["id"] not in args.only:
                continue
            ref = build_recording(rec, spec["speakers"], Path(tmp))
            (REF_DIR / f"{rec['id']}.json").write_text(json.dumps(ref, indent=1, ensure_ascii=False))
            print(f"{rec['id']}: {ref['duration_seconds']}s, {len(ref['utterances'])} utterances")
    if args.long:
        refs = [json.loads((REF_DIR / f"{r['id']}.json").read_text()) for r in spec["recordings"] if r["split"] == "eval"]
        long_ref = build_long(refs)
        (REF_DIR / "long01.json").write_text(json.dumps(long_ref, indent=1, ensure_ascii=False))
        print(f"long01: {long_ref['duration_seconds']}s")


if __name__ == "__main__":
    main()
