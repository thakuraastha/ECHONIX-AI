"""Append-only storage of transcript versions on top of ``BaseStorage``.

Layout::

    meetings/{meeting_id}/transcripts/{transcript_id}/v1_raw.json
    meetings/{meeting_id}/transcripts/{transcript_id}/v2_dictionary.json
    meetings/{meeting_id}/transcripts/{transcript_id}/v3_llm.json
    meetings/{meeting_id}/transcripts/{transcript_id}/manifest.json

A version file is written once and never rewritten.  ``manifest.json`` lists
the versions in order and is the only file that changes.
"""
from __future__ import annotations

import json
from typing import Optional

from core.storage.base import BaseStorage
from core.transcript.schema import TranscriptVersion, utcnow


class TranscriptStore:
    def __init__(self, storage: BaseStorage) -> None:
        self.storage = storage

    @staticmethod
    def prefix(meeting_id: str, transcript_id: str) -> str:
        return f"meetings/{meeting_id}/transcripts/{transcript_id}"

    def _manifest_key(self, meeting_id: str, transcript_id: str) -> str:
        return f"{self.prefix(meeting_id, transcript_id)}/manifest.json"

    def manifest(self, meeting_id: str, transcript_id: str) -> dict:
        key = self._manifest_key(meeting_id, transcript_id)
        if not self.storage.exists(key):
            return {"transcript_id": transcript_id, "meeting_id": meeting_id, "versions": []}
        return json.loads(self.storage.download(key))

    def version_key(self, meeting_id: str, transcript_id: str, version: TranscriptVersion) -> str:
        return f"{self.prefix(meeting_id, transcript_id)}/{version.version_id}.json"

    def save(self, meeting_id: str, transcript_id: str, version: TranscriptVersion) -> str:
        """Persist a version.  Re-saving identical content is a no-op (idempotent)."""
        key = self.version_key(meeting_id, transcript_id, version)
        manifest = self.manifest(meeting_id, transcript_id)
        content_hash = version.content_hash()
        for entry in manifest["versions"]:
            if entry["version"] == version.version:
                if entry["content_hash"] != content_hash or entry["stage"] != version.stage:
                    raise ValueError(
                        f"version {version.version} already exists with different content; "
                        "versions are immutable"
                    )
                return entry["key"]
        self.storage.upload(key, version.to_json().encode("utf-8"), "application/json")
        manifest["versions"].append({
            "version": version.version,
            "stage": version.stage,
            "key": key,
            "content_hash": content_hash,
            "parent_version": version.parent_version,
            "partial": version.partial,
            "created_at": version.created_at,
            "edit_count": len([e for e in version.edits if e.accepted]),
            "rejected_edit_count": len([e for e in version.edits if not e.accepted]),
        })
        manifest["updated_at"] = utcnow()
        self.storage.upload(self._manifest_key(meeting_id, transcript_id),
                            json.dumps(manifest, indent=1).encode("utf-8"), "application/json")
        return key

    def load(self, meeting_id: str, transcript_id: str, version: Optional[int] = None,
             stage: Optional[str] = None) -> Optional[TranscriptVersion]:
        entries = self.manifest(meeting_id, transcript_id)["versions"]
        if stage:
            entries = [e for e in entries if e["stage"] == stage]
        if version is not None:
            entries = [e for e in entries if e["version"] == version]
        if not entries:
            return None
        return TranscriptVersion.from_json(self.storage.download(entries[-1]["key"]))

    def latest(self, meeting_id: str, transcript_id: str) -> Optional[TranscriptVersion]:
        return self.load(meeting_id, transcript_id)

    def delete_all(self, meeting_id: str, transcript_id: str) -> None:
        manifest = self.manifest(meeting_id, transcript_id)
        for entry in manifest["versions"]:
            self.storage.delete(entry["key"])
        self.storage.delete(self._manifest_key(meeting_id, transcript_id))
