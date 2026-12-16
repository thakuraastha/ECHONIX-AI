"""Claim-level support, action-item verification, summary factuality and ASR metrics."""
from core.intelligence.actions import (
    ActionItem, extract_rule_based, reconcile, verify_item,
)
from core.intelligence.summary_factuality import introduced_unsupported, score_against_facts
from core.rag.claim_support import ClaimSupportChecker
from core.rag.rag_pipeline import RAGPipeline
from core.rag.schemas import GenerationResult, RetrievedChunk
from core.rag.segment_chunking import chunk_transcript_version
from core.transcript.schema import Segment, TranscriptVersion
from evaluation import asr_metrics as M


def _meeting():
    return TranscriptVersion("ev01", 1, "reference", [
        Segment("s0000", 0.5, 5.0, "The approved budget is 42,000 dollars.", "Tomasz", "Tomasz"),
        Segment("s0001", 5.4, 9.0, "Grace, can you migrate the schema by March 6?", "Priya", "Priya"),
        Segment("s0002", 9.3, 12.0, "Yes, I will finish the migration by March 6.", "Grace", "Grace"),
        Segment("s0003", 12.4, 15.0, "We should also run a load test with 5,000 users.", "Tomasz", "Tomasz"),
        Segment("s0004", 15.3, 18.0, "Let's discuss the load test next week. Nobody owns it yet.", "Priya", "Priya"),
        Segment("s0005", 18.3, 21.0, "Can someone set up dashboards?", "Priya", "Priya"),
        Segment("s0006", 21.3, 24.0, "Actually, cancel the dashboards.", "Priya", "Priya"),
    ])


def _sources():
    chunks = chunk_transcript_version(_meeting(), transcript_id="t1", meeting_id="ev01", title="Kickoff",
                                      meeting_date="2026-03-02", max_chars=10_000)
    return [RetrievedChunk(c.chunk_id, c.document_id, c.text, c.metadata, 1.0) for c in chunks]


def test_claim_with_right_number_is_supported_with_segment_evidence():
    result = ClaimSupportChecker().assess("The approved budget is 42,000 dollars [S1].", _sources())
    claim = result["claims"][0]
    assert result["status"] == "SUPPORTED"
    assert claim.evidence.segment_ids == ["s0000"]
    assert claim.evidence.start_time == 0.5 and claim.evidence.speaker == "Tomasz"


def test_claim_with_wrong_number_is_unsupported_even_with_word_overlap():
    result = ClaimSupportChecker().assess("The approved budget is 44,000 dollars [S1].", _sources())
    assert result["status"] == "UNSUPPORTED"
    assert "number 44000" in result["claims"][0].missing_critical


def test_claim_with_wrong_person_or_date_is_flagged():
    checker = ClaimSupportChecker()
    assert checker.assess("Arjun will migrate the schema by March 6 [S1].", _sources())["status"] != "SUPPORTED"
    assert checker.assess("Grace will migrate the schema by March 9 [S1].", _sources())["status"] != "SUPPORTED"


def test_abstention_is_recognised():
    assert ClaimSupportChecker().assess("INSUFFICIENT_EVIDENCE", _sources())["status"] == "ABSTAINED"


class _Retriever:
    def __init__(self, sources):
        self.sources = sources

    def search(self, *args, **kwargs):
        return list(self.sources)


class _LLM:
    def __init__(self, text):
        self.text = text

    def generate(self, prompt, model):
        self.prompt = prompt
        return GenerationResult(self.text, model, 5)


def _pipeline(answer):
    p = RAGPipeline.__new__(RAGPipeline)
    from core.rag.claim_support import ClaimSupportChecker as C
    from core.rag.model_router import ModelRouter
    from core.rag.query_classifier import QueryClassifier
    p.retriever, p.llm, p.checker = _Retriever(_sources()), _LLM(answer), C()
    p.classifier, p.router = QueryClassifier(), ModelRouter()
    return p


def test_pipeline_removes_unsupported_claims_and_keeps_supported_ones():
    p = _pipeline("Grace owns the schema migration [S1]. The budget is 44,000 dollars [S1].")
    result = p.ask("What happened?", ["ev01"], "auto", 5)
    assert "44,000" not in result["answer"] and "Grace" in result["answer"]
    assert len(result["removed_claims"]) == 1
    assert result["grounding_status"] == "PARTIALLY_SUPPORTED"
    assert result["citations"][0]["recording_id"] == "ev01"
    assert result["citations"][0]["transcript_version"] == "v1_reference"


def test_pipeline_abstains_when_nothing_is_supported():
    result = _pipeline("The mobile launch is on June 3 [S1].").ask("When is mobile?", ["ev01"], "auto", 5)
    assert result["abstained"] and result["grounding_status"] == "INSUFFICIENT_EVIDENCE"


def test_pipeline_reports_unknown_speaker_uncertainty():
    v = TranscriptVersion("r", 1, "raw", [Segment("s0000", 1.0, 3.0, "The budget is 42,000 dollars.")])
    chunks = chunk_transcript_version(v, transcript_id="t", meeting_id="r", title="T")
    p = _pipeline("The budget is 42,000 dollars [S1].")
    p.retriever = _Retriever([RetrievedChunk(c.chunk_id, c.document_id, c.text, c.metadata, 1.0) for c in chunks])
    result = p.ask("Budget?", ["r"], "auto", 5)
    assert any("speaker identity was not determined" in n for n in result["uncertainty"])


def test_rule_extraction_never_invents_owner_or_deadline():
    items = {i.evidence_segment_ids[0]: i for i in extract_rule_based(_meeting())}
    migration = items["s0001"]
    assert migration.owner == "Grace" and migration.deadline == "March 6" and migration.status == "agreed"
    load_test = items["s0003"]
    assert load_test.owner is None and load_test.deadline is None and load_test.status == "proposed"
    dashboards = items["s0005"]
    assert dashboards.status == "cancelled" and dashboards.history[-1]["segment_id"] == "s0006"


def test_verifier_strips_owner_and_deadline_not_in_evidence():
    item = ActionItem(task="run a load test", owner="Arjun", deadline="Friday", status="agreed",
                      evidence_segment_ids=["s0003"], quote="run a load test with 5,000 users",
                      recording_id="ev01", transcript_version="v1")
    verified = verify_item(item, _meeting())
    assert verified.owner is None and verified.deadline is None
    assert verified.status == "proposed"                    # suggestion not promoted
    assert any("owner 'Arjun' is not stated" in n for n in verified.notes)


def test_verifier_rejects_items_without_evidence():
    item = ActionItem(task="buy new laptops", owner="Grace", status="agreed", evidence_segment_ids=["s9999"],
                      recording_id="ev01", transcript_version="v1")
    verified = verify_item(item, _meeting())
    assert verified.verification == "unverified" and verified.owner is None and verified.status == "proposed"


def test_reconcile_tracks_revision_across_meetings():
    first = ActionItem(task="run the load test", status="proposed", recording_id="ev01")
    later = ActionItem(task="run the load test with 5,000 users", status="agreed", owner="Tomasz",
                       deadline="March 20", recording_id="ev02")
    tracked = reconcile([("2026-03-02", [first]), ("2026-03-09", [later])])
    assert len(tracked) == 1
    assert tracked[0].owner == "Tomasz" and tracked[0].deadline == "March 20"
    assert tracked[0].history[-1]["previous_status"] == "proposed"


def test_summary_factuality_detects_omission_contradiction_and_new_numbers():
    facts = [{"id": "f1", "type": "number", "required": [["42,000"]]},
             {"id": "f2", "type": "correction", "required": [["3.2"]], "forbidden": ["churn was 3.7"]},
             {"id": "f3", "type": "action", "required": [["grace"], ["migration"]]}]
    scored = score_against_facts("The budget is $42,000. Churn was 3.7 percent.", facts)
    outcomes = {f["fact_id"]: f["outcome"] for f in scored["facts"]}
    assert outcomes == {"f1": "preserved", "f2": "contradicted", "f3": "omitted"}
    extra = introduced_unsupported("Budget 42,000 approved by Helen on Tuesday.", "The budget is 42,000.")
    assert extra["names"] == ["Helen"] and extra["dates"] == ["tuesday"] and extra["numbers"] == []


def test_asr_metrics_normalise_formatting_but_not_values():
    ref = M.normalize_tokens("The budget is 42,000 dollars due March sixth.")
    assert M.wer(ref, M.normalize_tokens("The budget is $42,000 due March 6th."))["errors"] == 0
    wrong = M.wer(ref, M.normalize_tokens("The budget is $44,000 due March 6th."))
    crit = M.critical_errors(wrong["ops"], set())
    assert crit["classes"]["number"]["errors"] == 1


def test_correction_delta_counts_fixed_and_introduced_errors():
    ref = M.normalize_tokens("we chose northwind for kubernetes")
    raw = M.wer(ref, M.normalize_tokens("we chose north wind for cuban needs"))["ops"]
    new = M.wer(ref, M.normalize_tokens("we chose northwind for cuban needs today"))["ops"]
    delta = M.correction_delta(raw, new, {"northwind", "kubernetes"})
    assert delta["corrected"] >= 1 and delta["introduced"] >= 1


def test_speaker_attribution_uses_best_mapping_and_counts_unknown():
    ref = [{"start": 0, "end": 2, "speaker": "A"}, {"start": 2, "end": 4, "speaker": "B"},
           {"start": 4, "end": 6, "speaker": "A"}]
    hyp = [{"start": 0, "end": 2, "speaker": "SPEAKER_01"}, {"start": 2, "end": 4, "speaker": "SPEAKER_00"},
           {"start": 4, "end": 6, "speaker": "UNKNOWN"}]
    result = M.speaker_attribution(ref, hyp)
    assert result["mapping"] == {"SPEAKER_01": "A", "SPEAKER_00": "B"}
    assert result["unattributed"] == 1 and abs(result["attribution_error_rate"] - 1 / 3) < 1e-3


def test_wrong_citation_is_corrected_only_when_real_support_exists():
    v = TranscriptVersion("ev04", 1, "reference", [Segment("s0000", 0, 3, "Revenue was 2.4 million dollars.", "Liam", "Liam")])
    w = TranscriptVersion("ev05", 1, "reference", [Segment("s0000", 0, 3, "Roughly 3,100 orders failed.", "Mei", "Mei")])
    sources = []
    for ver, rid in ((v, "ev04"), (w, "ev05")):
        for c in chunk_transcript_version(ver, transcript_id=f"t-{rid}", meeting_id=rid, title=rid):
            sources.append(RetrievedChunk(c.chunk_id, c.document_id, c.text, c.metadata, 1.0))
    checker = ClaimSupportChecker()
    fixed = checker.assess("According to the evidence, roughly 3,100 orders failed [S1].", sources)
    assert fixed["status"] == "SUPPORTED"
    assert fixed["claims"][0].evidence.recording_id == "ev05"
    assert any("citation corrected" in r for r in fixed["claims"][0].reasons)
    wrong = checker.assess("Roughly 3,400 orders failed [S1].", sources)       # no source says 3,400
    assert wrong["status"] == "UNSUPPORTED"


def test_question_subject_exemption_never_covers_numbers():
    sources = _sources()
    checker = ClaimSupportChecker()
    ok = checker.assess("Grace will migrate the Atlas schema by March 6 [S1].", sources,
                        question="Who migrates the Atlas schema?")
    assert ok["status"] == "SUPPORTED"
    bad = checker.assess("The budget is 44,000 dollars [S1].", sources, question="Is the budget 44,000 dollars?")
    assert bad["status"] == "UNSUPPORTED"


def test_meeting_date_metadata_and_speaker_labels_are_not_treated_as_missing_names():
    v = TranscriptVersion("ev03", 1, "raw", [Segment("s0000", 0, 3, "We are not hiring extra nurses.", "SPEAKER_05")])
    chunks = chunk_transcript_version(v, transcript_id="t", meeting_id="ev03", title="Clinic intake", meeting_date="2026-04-14")
    sources = [RetrievedChunk(c.chunk_id, c.document_id, c.text, c.metadata, 1.0) for c in chunks]
    result = ClaimSupportChecker().assess(
        "No, the clinic is not hiring extra nurses, as stated by SPEAKER_05 on 2026-04-14 [S1].", sources)
    assert result["status"] == "SUPPORTED"


def test_unrelated_commitment_is_not_taken_as_acceptance_and_unassigned_is_respected():
    v = TranscriptVersion("ev01", 1, "reference", [
        Segment("s0000", 0, 3, "We should also run a load test with 5,000 concurrent users.", "Tomasz", "Tomasz"),
        Segment("s0001", 3, 6, "Let's discuss the load test next week. Nobody owns it yet.", "Priya", "Priya"),
        Segment("s0002", 6, 9, "I'll set up the Grafana dashboards before the launch.", "Arjun", "Arjun"),
    ])
    items = {i.evidence_segment_ids[0]: i for i in extract_rule_based(v)}
    load = items["s0000"]
    assert load.owner is None and load.status == "proposed"
    dashboards = items["s0002"]                            # not swallowed by the load-test item
    assert dashboards.owner == "Arjun" and dashboards.status == "agreed"


def test_reconcile_links_cancellation_to_the_original_task():
    first = ActionItem(task="Set up the Grafana dashboards", status="agreed", owner="Arjun", recording_id="ev01")
    later = ActionItem(task="Cancel Grafana dashboards", status="cancelled", recording_id="ev02")
    tracked = reconcile([("2026-03-02", [first]), ("2026-03-09", [later])])
    assert len(tracked) == 1 and tracked[0].status == "cancelled"
    assert tracked[0].history[-1]["previous_status"] == "agreed"


def test_summary_structure_and_context_are_not_counted_as_invented():
    summary = "## Action Items\n- **Owner:** Grace — migrate schema\n## Open Questions\nNone. Held on March 2, 2026 with Iliana."
    out = introduced_unsupported(summary, "Grace will migrate the schema.", context="Date: 2026-03-02 March 2, 2026")
    assert out["numbers"] == [] and out["names"] == ["Iliana"]
