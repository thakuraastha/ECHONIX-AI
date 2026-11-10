from dataclasses import dataclass

from core.llm.base import BaseLLM
from core.exceptions import AggregationError

AGGREGATION_SYSTEM_PROMPT = """You are a professional project-management assistant consolidating multiple meeting summaries into an overall progress report. Respond in English.

Use the supplied summaries to produce a cross-meeting report with these sections:

## Overall Progress
(An overview of progress across the project or topic)

## Cumulative Decisions
(Important decisions across all meetings, ordered by importance)

## Outstanding Action Items
(Incomplete actions, with their source meeting)

## Cross-meeting Open Questions
(Recurring or unresolved questions)

## Trends and Observations
(Patterns or trends visible across the meetings)"""

AGGREGATION_USER_PROMPT = """Below are summaries from {count} meetings. Produce a cross-meeting analysis:

{summaries_block}"""


@dataclass
class AggregationResult:
    content: str
    meeting_count: int
    meeting_ids: list


class MeetingAggregator:
    """Aggregates multiple meeting summaries into a cross-meeting report."""

    def __init__(self, llm: BaseLLM) -> None:
        self.llm = llm

    def aggregate(
        self,
        summaries: list[str],
        meeting_ids: list | None = None,
        meeting_labels: list[str] | None = None,
        system_prompt: str | None = None,
        extra_system_prompt: str | None = None,
    ) -> AggregationResult:
        """
        Aggregate multiple meeting summaries.

        Args:
            summaries: List of meeting summary texts
            meeting_ids: Optional list of meeting IDs for tracking
            meeting_labels: Optional labels for each meeting (e.g. dates or titles)
        """
        if not summaries:
            raise AggregationError("No summaries provided for aggregation.")
        if len(summaries) < 2:
            raise AggregationError("At least 2 summaries are required for aggregation.")

        labels = meeting_labels or [f"Meeting {i+1}" for i in range(len(summaries))]
        summaries_block = "\n\n".join(
            f"### {label}\n{summary}"
            for label, summary in zip(labels, summaries)
        )

        base_prompt = system_prompt or AGGREGATION_SYSTEM_PROMPT
        if extra_system_prompt:
            base_prompt = f"{base_prompt}\n\n{extra_system_prompt}"

        try:
            content = self.llm.chat(
                system_prompt=base_prompt,
                user_message=AGGREGATION_USER_PROMPT.format(
                    count=len(summaries),
                    summaries_block=summaries_block,
                ),
                temperature=0.3,
            )
            return AggregationResult(
                content=content,
                meeting_count=len(summaries),
                meeting_ids=meeting_ids or [],
            )
        except Exception as e:
            raise AggregationError(f"Aggregation failed: {e}") from e
