import csv
import json
import tempfile
from pathlib import Path

import pytest
from core.correction.dictionary import CorrectionDictionary
from core.correction.corrector import TranscriptCorrector, _clean_correction_response
from core.exceptions import CorrectionError
from tests.conftest import MockLLM


# ── Dictionary tests ──────────────────────────────────────────────────────────

def test_add_and_apply(empty_dictionary):
    empty_dictionary.add("get hub", "GitHub")
    result = empty_dictionary.apply("I use get hub to manage code")
    assert "GitHub" in result
    assert "get hub" not in result


def test_apply_multiple_entries(sample_dictionary):
    text = "There is a get hub project on get hub provided by Alibaba"
    result = sample_dictionary.apply(text)
    assert "GitHub" in result
    assert "Alibaba" in result


def test_longest_match_first():
    d = CorrectionDictionary()
    d.add("AI", "artificial intelligence")
    d.add("AI model", "AI Model")
    result = d.apply("We are discussing AI model issues")
    assert "AI Model" in result


def test_remove_entry(sample_dictionary):
    sample_dictionary.remove("get hub")
    result = sample_dictionary.apply("get hub")
    assert "GitHub" not in result
    assert "get hub" in result


def test_remove_nonexistent_does_not_raise(empty_dictionary):
    empty_dictionary.remove("missing term")  # Should not raise


def test_len(sample_dictionary):
    assert len(sample_dictionary) == 3


def test_contains(sample_dictionary):
    assert "get hub" in sample_dictionary
    assert "missing" not in sample_dictionary


def test_to_prompt_hint(sample_dictionary):
    hint = sample_dictionary.to_prompt_hint()
    assert "→" in hint
    assert "get hub" in hint


def test_empty_dictionary_prompt_hint(empty_dictionary):
    assert empty_dictionary.to_prompt_hint() == ""


def test_load_csv(tmp_path):
    csv_file = tmp_path / "dict.csv"
    csv_file.write_text("wrong,correct\nerrorA,correctA\nerrorB,correctB\n", encoding="utf-8")
    d = CorrectionDictionary()
    d.load_csv(csv_file)
    assert len(d) == 2
    assert d.apply("errorA errorB") == "correctA correctB"


def test_load_csv_with_bom(tmp_path):
    csv_file = tmp_path / "dict_bom.csv"
    # Write with BOM (common in Windows) — utf-8-sig adds the BOM automatically
    csv_file.write_bytes(
        "wrong,correct\nAlibaba,Alibaba\n".encode("utf-8-sig")
    )
    d = CorrectionDictionary()
    d.load_csv(csv_file)
    assert "Alibaba" in d


def test_load_json(tmp_path):
    json_file = tmp_path / "dict.json"
    json_file.write_text(json.dumps({"incorrect": "correct", "A": "B"}), encoding="utf-8")
    d = CorrectionDictionary()
    d.load_json(json_file)
    assert len(d) == 2
    assert d.apply("incorrect A") == "correct B"


# ── Corrector tests ───────────────────────────────────────────────────────────

def test_corrector_calls_llm(mock_llm, sample_dictionary):
    mock_llm.response = "Corrected transcript"
    corrector = TranscriptCorrector(llm=mock_llm, dictionary=sample_dictionary)
    result = corrector.correct("Original transcript get hub")
    assert result == "Corrected transcript"
    assert len(mock_llm.calls) == 1


def test_corrector_applies_dictionary_before_llm(sample_dictionary):
    received_texts = []

    class CaptureLLM(MockLLM):
        def complete(self, messages, **kwargs):
            received_texts.append(messages[-1].content)
            return super().complete(messages, **kwargs)

    llm = CaptureLLM()
    corrector = TranscriptCorrector(llm=llm, dictionary=sample_dictionary)
    corrector.correct("get hub is an open-source platform")
    # Dictionary should have replaced get hub with GitHub before the LLM sees it
    assert any("GitHub" in t for t in received_texts)


def test_corrector_empty_transcript_returns_unchanged(mock_llm):
    corrector = TranscriptCorrector(llm=mock_llm)
    result = corrector.correct("")
    assert result == ""
    assert len(mock_llm.calls) == 0


def test_corrector_whitespace_transcript_returns_unchanged(mock_llm):
    corrector = TranscriptCorrector(llm=mock_llm)
    result = corrector.correct("   ")
    assert result == "   "


def test_corrector_llm_error_raises_correction_error(sample_dictionary):
    from core.exceptions import CorrectionError, LLMError

    class FailingLLM(MockLLM):
        def complete(self, messages, **kwargs):
            raise LLMError("connection timeout")

    corrector = TranscriptCorrector(llm=FailingLLM(), dictionary=sample_dictionary)
    with pytest.raises(CorrectionError):
        corrector.correct("some transcript")


def test_corrector_without_dictionary(mock_llm):
    mock_llm.response = "corrected"
    corrector = TranscriptCorrector(llm=mock_llm)
    result = corrector.correct("raw transcript")
    assert result == "corrected"


def test_clean_correction_response_removes_model_commentary():
    response = """Here's the corrected transcript:

The launch is approved for Friday.

Corrections:

* Fixed punctuation.
"""
    assert _clean_correction_response(response) == "The launch is approved for Friday."
