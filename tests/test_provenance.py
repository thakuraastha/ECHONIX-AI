"""Transcript versioning, dictionary safety, guarded segment correction and segment chunking."""
import json

import pytest

from core.correction.dictionary import CorrectionDictionary
from core.correction.segment_corrector import SegmentCorrector, parse_segment_json
from core.rag.segment_chunking import chunk_segments, chunk_transcript_version
from core.transcript.schema import Segment, TranscriptVersion, segments_from_plain_text
from core.transcript.store import TranscriptStore
from tests.conftest import MockLLM


def _version():
    return TranscriptVersion("rec1", 1, "raw", [
        Segment("s0000", 0.0, 4.2, "The budget is 42,000 dollars for North Wind.", "SPEAKER_00"),
        Segment("s0001", 4.2, 7.9, "Grace will migrate the post gress schema by March 6.", "SPEAKER_01"),
        Segment("s0002", 7.9, 9.0, "We are not hiring.", "SPEAKER_00"),
    ])


def test_versions_are_immutable_and_idempotent(mock_storage):
    store = TranscriptStore(mock_storage)
    v1 = _version()
    key = store.save("m1", "t1", v1)
    assert store.save("m1", "t1", v1) == key                # identical re-save is a no-op
    changed = _version()
    changed.segments[0].text = "The budget is 44,000 dollars."
    with pytest.raises(ValueError):
        store.save("m1", "t1", changed)                    # cannot silently overwrite v1
    assert len(store.manifest("m1", "t1")["versions"]) == 1


def test_derive_refuses_to_move_timestamps_or_drop_segments():
    v1 = _version()
    moved = [Segment(**{**s.to_dict(), "start": s.start + 1}) for s in v1.segments]
    with pytest.raises(ValueError):
        v1.derive("dictionary", moved, [])
    with pytest.raises(ValueError):
        v1.derive("dictionary", v1.segments[:2], [])


def test_dictionary_respects_word_boundaries():
    d = CorrectionDictionary()
    d.add("Al", "Alice")
    d.add("North Wind", "Northwind")
    text, fired = d.apply_with_trace("Also, Al said North Wind is fine. Northwind!")
    assert text == "Also, Alice said Northwind is fine. Northwind!"
    assert fired == ["Al→Alice", "North Wind→Northwind"]


def test_dictionary_stage_keeps_original_and_records_edits(mock_storage):
    d = CorrectionDictionary()
    d.add("North Wind", "Northwind")
    v2 = SegmentCorrector(d).apply_dictionary(_version())
    assert v2.version == 2 and v2.parent_version == 1 and v2.stage == "dictionary"
    assert v2.segments[0].text.endswith("for Northwind.")
    assert [(e.segment_id, e.before, e.rule) for e in v2.edits] == [
        ("s0000", "The budget is 42,000 dollars for North Wind.", "North Wind→Northwind")]
    assert [s.start for s in v2.segments] == [0.0, 4.2, 7.9]


def test_guard_rejects_meaning_changing_llm_edits_and_keeps_good_ones():
    reply = json.dumps({
        "s0000": "The budget is 44,000 dollars for Northwind.",          # number changed -> reject
        "s0001": "Grace will migrate the PostgreSQL schema by March 6.",  # glossary fix -> accept
        "s0002": "We are hiring.",                                        # negation dropped -> reject
    })
    d = CorrectionDictionary()
    d.add("post gress", "PostgreSQL")
    d.add("North Wind", "Northwind")
    corrector = SegmentCorrector(d, MockLLM(reply), guard=True)
    v = corrector.apply_llm(_version())
    texts = [s.text for s in v.segments]
    assert texts[0].startswith("The budget is 42,000")
    assert texts[1] == "Grace will migrate the PostgreSQL schema by March 6."
    assert texts[2] == "We are not hiring."
    rejected = {e.segment_id: e.rejection_reason for e in v.edits if not e.accepted}
    assert rejected["s0000"].startswith("meaning_change:numbers")
    assert rejected["s0002"].startswith("meaning_change:negations")
    assert "llm_edit_rejected" in v.segments[0].flags


def test_unguarded_llm_applies_everything_but_still_records_it():
    reply = json.dumps({"s0000": "The budget is 44,000 dollars."})
    v = SegmentCorrector(CorrectionDictionary(), MockLLM(reply), guard=False).apply_llm(_version())
    assert v.segments[0].text == "The budget is 44,000 dollars."
    assert v.edits[0].before.startswith("The budget is 42,000")


def test_llm_failure_marks_version_partial_and_keeps_text():
    class Broken(MockLLM):
        def complete(self, messages, **kwargs):
            raise RuntimeError("model timed out")
    v = SegmentCorrector(CorrectionDictionary(), Broken(), guard=True).apply_llm(_version())
    assert v.partial and v.producer["failed_batches"]
    assert [s.text for s in v.segments] == [s.text for s in _version().segments]


def test_parse_segment_json_tolerates_fences():
    assert parse_segment_json('```json\n{"s0001": "hi"}\n```') == {"s0001": "hi"}


def test_plain_text_without_timestamps_is_marked_untimed():
    segs = segments_from_plain_text("[00:10] Maya: Ship Friday.\nUntimed line here.")
    assert segs[0].start == 10 and segs[0].speaker_name == "Maya"
    assert segs[1].start == -1                      # never invent a time


def test_segment_chunks_carry_exact_provenance():
    chunks = chunk_transcript_version(_version(), transcript_id="t1", meeting_id="m1", title="Kickoff",
                                      meeting_date="2026-03-02", max_chars=120, overlap_segments=0)
    assert len(chunks) >= 2
    first = chunks[0].metadata
    assert first["recording_id"] == "m1" and first["transcript_version"] == "v1_raw"
    assert first["start_time"] == 0.0 and first["meeting_date"] == "2026-03-02"
    segs = chunk_segments(first)
    assert segs[0]["segment_id"] == "s0000" and segs[0]["speaker"] == "SPEAKER_00"
    assert chunks[0].text.startswith("[00:00:00] SPEAKER_00:")
