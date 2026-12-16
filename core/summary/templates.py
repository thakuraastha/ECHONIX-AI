from dataclasses import dataclass, field
from datetime import date

from core.exceptions import PromptValidationError


@dataclass
class MeetingContext:
    """Context for generating a meeting summary. Only date is required."""
    date: str                                        # ISO format: YYYY-MM-DD
    meeting_type: str = "general"
    participants: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def validate(self) -> None:
        if not self.date:
            raise PromptValidationError("Missing required field: date")

    def render_context_block(self) -> str:
        lines = [f"Date: {self.date}"]
        if self.meeting_type:
            lines.append(f"Meeting type: {self.meeting_type}")
        if self.participants:
            lines.append(f"Participants: {', '.join(self.participants)}")
        if self.topics:
            topics_str = "\n".join(f"- {t}" for t in self.topics)
            lines.append(f"Topics:\n{topics_str}")
        if self.extra:
            extra_str = "\n".join(f"- {k}: {v}" for k, v in self.extra.items())
            lines.append(f"Additional information:\n{extra_str}")
        return "\n".join(lines)


@dataclass
class PromptTemplate:
    name: str
    scene: str
    system_prompt: str
    is_builtin: bool = True


_WEEKLY_STANDUP_PROMPT = """You are a professional meeting-notes assistant preparing weekly standup summaries. Respond in English.

Use only the supplied meeting context and transcript. Produce a structured summary with these sections:

## Meeting Summary
(A 2–3 sentence overview)

## Weekly Progress
(Progress updates by person or workstream)

## Decisions
(Decisions made in this meeting, as bullet points)

## Action Items
(Format: - [ ] Owner (or "owner not stated"): task)

## Open Questions
(Items that still require discussion or resolution)"""

_PROJECT_REVIEW_PROMPT = """You are a professional meeting-notes assistant preparing project review summaries. Respond in English.

Use only the supplied meeting context and transcript. Produce a structured summary with these sections:

## Meeting Summary
(A 2–3 sentence overview)

## Project Status
(Progress, risks, and issues)

## Discussion Highlights
(Important topics and conclusions)

## Decisions
(Decisions made in this meeting, as bullet points)

## Action Items
(Format: - [ ] Owner (or "owner not stated"): task, due date (or "no deadline stated"))

## Risks and Considerations"""

_CLIENT_INTERVIEW_PROMPT = """You are a professional meeting-notes assistant preparing customer interview summaries. Respond in English.

Use only the supplied meeting context and transcript. Produce a structured summary with these sections:

## Interview Summary
(A 2–3 sentence overview)

## Customer Needs
(Requirements and expectations expressed by the customer)

## Pain Points and Challenges
(Problems the customer is facing)

## Discussion Highlights
(Important discussion points)

## Follow-up Actions
(Format: - [ ] Owner (or "owner not stated"): task)

## Notes"""

_GENERAL_PROMPT = """You are a professional meeting-notes assistant. Respond in English.

Use only the supplied meeting context and transcript. Produce a structured summary with these sections:

## Meeting Summary
(A 2–3 sentence overview)

## Discussion Highlights

## Decisions

## Action Items
(Format: - [ ] Owner (or "owner not stated"): task)

## Open Questions"""


BUILTIN_TEMPLATES: dict[str, PromptTemplate] = {
    "weekly_standup": PromptTemplate(
        name="Weekly Standup",
        scene="weekly_standup",
        system_prompt=_WEEKLY_STANDUP_PROMPT,
    ),
    "project_review": PromptTemplate(
        name="Project Review",
        scene="project_review",
        system_prompt=_PROJECT_REVIEW_PROMPT,
    ),
    "client_interview": PromptTemplate(
        name="Customer Interview",
        scene="client_interview",
        system_prompt=_CLIENT_INTERVIEW_PROMPT,
    ),
    "general": PromptTemplate(
        name="General Meeting",
        scene="general",
        system_prompt=_GENERAL_PROMPT,
    ),
}


def get_template(scene: str) -> PromptTemplate:
    if scene not in BUILTIN_TEMPLATES:
        raise ValueError(f"Unknown scene '{scene}'. Available: {list(BUILTIN_TEMPLATES.keys())}")
    return BUILTIN_TEMPLATES[scene]
