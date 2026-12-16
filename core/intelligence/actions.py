"""Evidence-verified action items and decisions.

Extraction (rule-based or LLM) only *proposes* items.  A deterministic
verifier then decides what may be stated:

* the cited segments must exist and contain the quoted evidence;
* an **owner** is kept only if the name appears in the evidence, or the
  evidence is a first-person commitment ("I'll …") by a speaker whose label is
  known — then the owner is that label, never a guessed name;
* a **deadline** is kept only if its date/number tokens appear in the evidence;
* an item is ``agreed`` only if the evidence (or the next turns) contains an
  explicit agreement cue; otherwise it stays ``proposed``;
* later turns that reject, cancel or revise an item change its status and
  are recorded in ``history`` instead of being merged away;
* objections are kept in ``disagreement`` rather than reported as consensus.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Optional

from core.factcheck.critical import extract_dates, extract_names, extract_numbers, normalize_unicode
from core.rag.claim_support import _coverage, content_words
from core.transcript.schema import UNKNOWN_SPEAKER, Segment, TranscriptVersion, format_ts

PROPOSED, AGREED, REJECTED, REVISED, CANCELLED = "proposed", "agreed", "rejected", "revised", "cancelled"
STATUSES = (PROPOSED, AGREED, REJECTED, REVISED, CANCELLED)
VERIFIED, PARTIAL, UNVERIFIED = "verified", "partially_verified", "unverified"

_COMMIT = re.compile(r"\b(?:i'?ll|i will|i can take|i'?m going to|i will take|leave it with me|i'?ll handle|i'?ll own)\b", re.I)
_REQUEST = re.compile(r"\b(?:can you|could you|would you|please|will you|you(?:'ll| will) need to|needs? to|"
                      r"we need to|we should|let'?s|action item|someone (?:should|needs to)|(?:can|could) someone|"
                      r"assign(?:ed)? to)\b", re.I)
_AGREE = re.compile(r"\b(?:agreed|yes|yep|sure|okay|ok|sounds good|will do|deal|done|that works|confirmed|"
                    r"decided|let'?s do (?:it|that)|go with|approved|i'?ll do it|happy to)\b", re.I)
_REJECT = re.compile(r"\b(?:no,? let'?s not|we won'?t|not doing|let'?s not|drop (?:it|that)|reject(?:ed)?|"
                     r"i disagree|i don'?t think we should|not a good idea|we shouldn'?t)\b", re.I)
_CANCEL = re.compile(r"\b(?:cancel(?:led)?|scrap (?:it|that)|no longer needed|call(?:ed)? off|not needed anymore|"
                     r"forget (?:it|that)|drop(?:ped)? the)\b", re.I)
_REVISE = re.compile(r"\b(?:actually|instead|change (?:that|it) to|move (?:it|that) to|push (?:it|that) to|"
                     r"correction|let me correct|revise[ds]?|rather than|not .{1,20} but)\b", re.I)
_UNASSIGNED = re.compile(r"\b(?:nobody|no one|no-one) (?:owns|has|is assigned)|\bnot (?:yet )?assigned\b|"
                         r"\bhaven'?t assigned\b|\bunassigned\b|\bno owner\b|\b(?:on|for) next week'?s agenda\b", re.I)
_DISAGREE = re.compile(r"\b(?:i disagree|i don'?t agree|i'?m not sure (?:about|that)|i have concerns|"
                       r"that won'?t work|i object|not convinced|push back)\b", re.I)


@dataclass
class ActionItem:
    task: str
    status: str = PROPOSED
    owner: Optional[str] = None
    owner_source: str = "not_established"     # explicit_name | speaker_label | not_established
    deadline: Optional[str] = None
    recording_id: Optional[str] = None
    transcript_version: Optional[str] = None
    evidence_segment_ids: list[str] = field(default_factory=list)
    quote: str = ""
    speaker: Optional[str] = None
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    verification: str = UNVERIFIED
    notes: list[str] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    disagreement: list[dict] = field(default_factory=list)
    kind: str = "action"                       # action | decision
    extractor: str = "rules"

    @property
    def id(self) -> str:
        key = f"{self.recording_id}|{self.transcript_version}|{','.join(self.evidence_segment_ids)}|{self.task.lower()}"
        return str(uuid.uuid5(uuid.NAMESPACE_URL, key))

    def to_dict(self) -> dict:
        data = asdict(self)
        data["id"] = self.id
        data["timestamp"] = format_ts(self.start_time) if self.start_time is not None else None
        return data


# ── Rule-based extraction (deterministic baseline) ─────────────────────────
def _task_text(text: str) -> str:
    cleaned = re.sub(r"^(?:so|okay|ok|alright|right|and|well|um|uh)[, ]+", "", text.strip(), flags=re.I)
    return cleaned.rstrip(" .?!")


def extract_rule_based(version: TranscriptVersion) -> list[ActionItem]:
    items: list[ActionItem] = []
    segs = version.segments
    consumed: set[str] = set()   # replies already used as another item's agreement evidence
    for i, seg in enumerate(segs):
        text = seg.text
        if seg.id in consumed:
            continue
        if not (_COMMIT.search(text) or _REQUEST.search(text)):
            continue
        if _REJECT.search(text) or _CANCEL.search(text):
            continue
        is_decision = bool(re.search(r"\b(?:decided|we(?:'ll| will) go with|decision)\b", text, re.I))
        item = ActionItem(task=_task_text(text), recording_id=version.recording_id,
                          transcript_version=version.version_id, evidence_segment_ids=[seg.id],
                          quote=text, kind="decision" if is_decision else "action", extractor="rules")
        # agreement can come from the same turn or one of the next two turns by another speaker
        task_words = content_words(text)
        for offset, follow in enumerate(segs[i + 1:i + 3]):
            if _UNASSIGNED.search(follow.text):
                break                       # "Nobody owns it yet" — explicitly not accepted
            if follow.speaker == seg.speaker and seg.speaker != UNKNOWN_SPEAKER:
                continue
            accepts = (_AGREE.search(follow.text) or _COMMIT.search(follow.text)) and not _REJECT.search(follow.text)
            # Only a reply that is about this task, or a short acknowledgement right after it,
            # counts as acceptance; a commitment to something else does not.
            on_topic = _coverage(task_words, content_words(follow.text)) >= 0.25
            short_ack = offset == 0 and _AGREE.search(follow.text) and len(follow.text.split()) <= 14
            if accepts and (on_topic or short_ack):
                item.evidence_segment_ids.append(follow.id)
                consumed.add(follow.id)
                break
        items.append(item)
    return [verify_item(item, version) for item in items]


# ── LLM extraction ─────────────────────────────────────────────────────────
LLM_ACTION_PROMPT = """Extract action items and decisions from the meeting transcript.

Return a JSON array. Each element:
{"task": str, "kind": "action"|"decision", "status": "proposed"|"agreed"|"rejected"|"revised"|"cancelled",
 "owner": str|null, "deadline": str|null, "evidence_segment_ids": [segment ids], "quote": exact words from the transcript}

Rules:
- Use status "agreed" only when someone explicitly accepts or commits. A suggestion is "proposed".
- owner: only a person explicitly named or the speaker label who explicitly committed. Otherwise null.
- deadline: only a date or time explicitly said for this task. Otherwise null.
- If a later turn rejects, cancels or changes an item, set that status and cite the later segment as well.
- Speaker labels like SPEAKER_00 or UNKNOWN are not names.
- Reply with the JSON array only."""


def render_for_extraction(version: TranscriptVersion) -> str:
    return "\n".join(f"[{s.id} {format_ts(s.start)} {s.display_speaker}] {s.text}" for s in version.segments)


def parse_items_json(raw: str) -> list[dict]:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I)
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        obj_start = text.find("{")
        if obj_start >= 0:
            data = json.loads(text[obj_start:text.rfind("}") + 1])
            return data.get("items", []) if isinstance(data, dict) else []
        return []
    data = json.loads(text[start:end + 1])
    return [d for d in data if isinstance(d, dict)]


def extract_with_llm(version: TranscriptVersion, llm, max_segments: int = 80) -> tuple[list[ActionItem], list[str]]:
    """Return verified items and a list of extraction errors (never raises on bad JSON)."""
    items: list[ActionItem] = []
    errors: list[str] = []
    segs = version.segments
    for start in range(0, len(segs), max_segments):
        window = TranscriptVersion(version.recording_id, version.version, version.stage, segs[start:start + max_segments])
        try:
            reply = llm.chat(system_prompt=LLM_ACTION_PROMPT, user_message=render_for_extraction(window), temperature=0.0)
            raw_items = parse_items_json(reply)
        except Exception as exc:
            errors.append(f"segments {start}-{start + max_segments}: {exc}")
            continue
        for raw in raw_items:
            status = str(raw.get("status") or PROPOSED).lower()
            item = ActionItem(
                task=str(raw.get("task") or "").strip(),
                kind="decision" if str(raw.get("kind", "")).lower() == "decision" else "action",
                status=status if status in STATUSES else PROPOSED,
                owner=(str(raw["owner"]).strip() or None) if raw.get("owner") else None,
                deadline=(str(raw["deadline"]).strip() or None) if raw.get("deadline") else None,
                evidence_segment_ids=[str(x) for x in (raw.get("evidence_segment_ids") or [])],
                quote=str(raw.get("quote") or ""),
                recording_id=version.recording_id,
                transcript_version=version.version_id,
                extractor="llm",
            )
            if item.task:
                items.append(verify_item(item, version))
    return items, errors


# ── Verification ───────────────────────────────────────────────────────────
def _segments(version: TranscriptVersion, ids: list[str]) -> list[Segment]:
    lookup = {s.id: s for s in version.segments}
    return [lookup[i] for i in ids if i in lookup]


def verify_item(item: ActionItem, version: TranscriptVersion) -> ActionItem:
    notes = list(item.notes)
    evidence = _segments(version, item.evidence_segment_ids)
    missing_ids = [i for i in item.evidence_segment_ids if i not in {s.id for s in evidence}]
    if missing_ids:
        notes.append(f"cited segments do not exist: {', '.join(missing_ids)}")
    if not evidence:
        # Try to locate the quote; never accept an item without a real transcript span.
        evidence = _locate_quote(item.quote or item.task, version)
        if evidence:
            notes.append("evidence located by quote search")
    item.evidence_segment_ids = [s.id for s in evidence]
    if not evidence:
        item.verification = UNVERIFIED
        item.owner, item.owner_source, item.deadline = None, "not_established", None
        if item.status == AGREED:
            item.status = PROPOSED
        notes.append("no supporting transcript span; owner, deadline and agreement removed")
        item.notes = notes
        return item

    ev_text = " ".join(s.text for s in evidence)
    first = evidence[0]
    item.start_time = first.start if first.start >= 0 else None
    item.end_time = max(s.end for s in evidence) if first.start >= 0 else None
    item.speaker = first.display_speaker
    if not item.quote:
        item.quote = first.text

    quote_ok = _coverage(content_words(item.quote), content_words(ev_text)) >= 0.6 if item.quote else True
    task_ok = _coverage(content_words(item.task), content_words(ev_text)) >= 0.4

    # Owner
    if item.owner:
        owner_l = item.owner.lower()
        names_in_ev = {n.lower() for n in extract_names(ev_text)}
        speaker_labels = {s.display_speaker.lower() for s in evidence}
        if any(part in names_in_ev or re.search(rf"\b{re.escape(part)}\b", ev_text.lower())
               for part in owner_l.split()):
            item.owner_source = "explicit_name"
        elif owner_l in speaker_labels and any(_COMMIT.search(s.text) and s.display_speaker.lower() == owner_l for s in evidence):
            item.owner_source = "speaker_label"
        else:
            notes.append(f"owner '{item.owner}' is not stated in the evidence; removed")
            item.owner, item.owner_source = None, "not_established"
    if not item.owner:
        committed = [s for s in evidence if _COMMIT.search(s.text)]
        addressed = _addressed_name(ev_text)
        if addressed and (committed or any(_AGREE.search(s.text) for s in evidence[1:])):
            # "Grace, can you …?" — "Yes, I will": the explicitly named person owns it.
            item.owner, item.owner_source = addressed, "explicit_name"
            if committed and committed[0].speaker_name is None and committed[0].display_speaker != UNKNOWN_SPEAKER:
                notes.append(f"assignment to {addressed} accepted by {committed[0].display_speaker}")
        elif committed:
            spk = committed[0]
            if spk.display_speaker != UNKNOWN_SPEAKER:
                item.owner, item.owner_source = spk.display_speaker, "speaker_label"
                if spk.speaker_name is None:
                    notes.append(f"owner is the unnamed diarization label {spk.display_speaker}")
            else:
                notes.append("first-person commitment by an unidentified speaker; owner not established")
        elif addressed:
            notes.append(f"{addressed} was asked but did not explicitly accept; owner not established")

    # Deadline
    if item.deadline:
        dl_tokens = extract_dates(item.deadline) + extract_numbers(item.deadline)
        ev_tokens = extract_dates(ev_text) + extract_numbers(ev_text)
        if not dl_tokens or not all(t in ev_tokens for t in dl_tokens):
            notes.append(f"deadline '{item.deadline}' is not stated in the evidence; removed")
            item.deadline = None
    if not item.deadline:
        item.deadline = _deadline_phrase(ev_text)

    # Status
    later = _following(version, evidence[-1].id, 3)
    unassigned = next((s for s in evidence + later[:1] if _UNASSIGNED.search(s.text)), None)
    if unassigned is not None:
        if item.owner:
            notes.append(f"owner '{item.owner}' removed: the meeting said the task is unassigned")
        item.owner, item.owner_source = None, "not_established"
        if item.status == AGREED:
            item.status = PROPOSED
        notes.append(f"explicitly unassigned in {unassigned.id}")
    if item.status == AGREED and not any(_AGREE.search(s.text) or _COMMIT.search(s.text) for s in evidence):
        notes.append("no explicit agreement in the evidence; status set to proposed")
        item.status = PROPOSED
    if unassigned is None and item.status == PROPOSED and any(_COMMIT.search(s.text) for s in evidence):
        item.status = AGREED
    if unassigned is None and item.status == PROPOSED and len(evidence) > 1 and any(_AGREE.search(s.text) for s in evidence[1:]):
        item.status = AGREED
    for position, seg in enumerate(later):
        # A later cue only applies to this item if it is about the same topic, or it is the
        # very next turn and refers back ("cancel that").
        on_topic = _coverage(content_words(item.task), content_words(seg.text)) >= 0.2 or (
            position == 0 and re.search(r"\b(?:it|that|this)\b", seg.text, re.I) is not None)
        if not on_topic:
            continue
        if _CANCEL.search(seg.text):
            item.history.append({"status": CANCELLED, "segment_id": seg.id, "quote": seg.text})
            item.status = CANCELLED
        elif _REJECT.search(seg.text) and item.status != AGREED:
            item.history.append({"status": REJECTED, "segment_id": seg.id, "quote": seg.text})
            item.status = REJECTED
        elif _REVISE.search(seg.text) and _coverage(content_words(item.task), content_words(seg.text)) >= 0.2:
            item.history.append({"status": REVISED, "segment_id": seg.id, "quote": seg.text,
                                 "deadline": _deadline_phrase(seg.text)})
            item.status = REVISED
            new_deadline = _deadline_phrase(seg.text)
            if new_deadline:
                item.deadline = new_deadline
        if _DISAGREE.search(seg.text):
            item.disagreement.append({"segment_id": seg.id, "speaker": seg.display_speaker, "quote": seg.text})
    for seg in evidence:
        if _DISAGREE.search(seg.text):
            item.disagreement.append({"segment_id": seg.id, "speaker": seg.display_speaker, "quote": seg.text})

    item.verification = VERIFIED if (quote_ok and task_ok) else PARTIAL
    if not task_ok:
        notes.append("task wording is only loosely supported by the evidence")
    item.notes = notes
    return item


def _locate_quote(quote: str, version: TranscriptVersion) -> list[Segment]:
    words = content_words(quote)
    if not words:
        return []
    best, score = None, 0.0
    for seg in version.segments:
        cov = _coverage(words, content_words(seg.text))
        if cov > score:
            best, score = seg, cov
    return [best] if best and score >= 0.6 else []


def _following(version: TranscriptVersion, segment_id: str, count: int) -> list[Segment]:
    ids = [s.id for s in version.segments]
    if segment_id not in ids:
        return []
    i = ids.index(segment_id)
    return version.segments[i + 1:i + 1 + count]


def _addressed_name(text: str) -> Optional[str]:
    match = re.search(r"\b([A-Z][a-z]+),\s+(?:can|could|would|will|please)\b", normalize_unicode(text))
    if match and match.group(1).lower() not in {"ok", "okay", "so", "well", "now", "yes", "right"}:
        return match.group(1)
    match = re.search(r"\b(?:assign(?:ed)? (?:it |this )?to|owner is|owned by)\s+([A-Z][a-z]+)", normalize_unicode(text))
    return match.group(1) if match else None


_DEADLINE = re.compile(
    r"\b(?:by|before|until|due|no later than|on)\s+((?:the\s+)?(?:end of (?:the )?(?:day|week|month|quarter|sprint)|"
    r"(?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|tomorrow|today|tonight|"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2}(?:st|nd|rd|th)?|"
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:january|february|march|april|may|june|july|august|september|october|november|december)|"
    r"\d{4}-\d{2}-\d{2}|q[1-4]))",
    re.I,
)


def _deadline_phrase(text: str) -> Optional[str]:
    match = _DEADLINE.search(normalize_unicode(text))
    return match.group(1).strip() if match else None


# ── Cross-meeting reconciliation ───────────────────────────────────────────
_ACTION_VERBS = {"set", "up", "cancel", "cancelled", "canceled", "run", "add", "do", "make", "create", "finish", "send",
                 "prepare", "own", "owns", "will", "need", "needs", "should", "please", "can", "move", "drop", "start"}


def reconcile(meetings: list[tuple[str, list[ActionItem]]], threshold: float = 0.6) -> list[ActionItem]:
    """Merge items across chronologically ordered meetings, keeping history.

    ``meetings`` is ``[(meeting_date_or_label, items), ...]`` oldest first.  A
    later item that matches an earlier one updates its current state, and the
    earlier state is preserved in ``history`` — nothing is silently overwritten.
    """
    tracked: list[ActionItem] = []
    for label, items in meetings:
        for item in items:
            match = None
            best = 0.0
            for existing in tracked:
                a, b = content_words(existing.task), content_words(item.task)
                if not a or not b:
                    continue
                a, b = a - _ACTION_VERBS, b - _ACTION_VERBS
                shared = a & b
                sim = len(shared) / max(1, min(len(a), len(b))) if len(shared) >= 2 else 0.0
                if sim > best:
                    best, match = sim, existing
            if match and best >= threshold:
                match.history.append({
                    "meeting": label, "status": item.status, "owner": item.owner, "deadline": item.deadline,
                    "recording_id": item.recording_id, "segment_ids": item.evidence_segment_ids,
                    "quote": item.quote, "previous_status": match.status, "previous_deadline": match.deadline,
                })
                if item.status in (CANCELLED, REJECTED, REVISED) or item.deadline != match.deadline:
                    match.status = item.status if item.status != AGREED else REVISED
                if item.deadline:
                    match.deadline = item.deadline
                if item.owner:
                    match.owner, match.owner_source = item.owner, item.owner_source
                match.disagreement.extend(item.disagreement)
            else:
                item.history.insert(0, {"meeting": label, "status": item.status, "owner": item.owner,
                                        "deadline": item.deadline, "recording_id": item.recording_id,
                                        "segment_ids": item.evidence_segment_ids, "quote": item.quote})
                tracked.append(item)
    return tracked
