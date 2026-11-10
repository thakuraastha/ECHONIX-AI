# Weekly Report Prompt Authoring Guide

This guide explains how to adapt the weekly-report prompt in [`prompt.md`](prompt.md) for a real team.

## 1. Prompt structure

The template has four parts:

1. **Role** defines the assistant's identity and objective.
2. **Strict Processing Rules** defines non-negotiable logic and formatting.
3. **Member Role Matrix** helps infer speakers and task owners.
4. **Output Template** fixes the report structure.

Keep these responsibilities separate. Mixing team data, formatting rules, and output content makes the prompt harder to maintain.

## 2. Member Role Matrix

The role matrix has the strongest influence on ownership attribution. Every member should have:

- **Role definition:** one sentence describing responsibility boundaries.
- **Technical keywords:** distinctive products, systems, workflows, and technical terms associated with that person.
- **Arbitration rule:** an optional rule for resolving overlapping discussions.

### Role definitions

Good role definitions describe concrete ownership:

```text
Owns backend APIs and the data layer; does not own frontend implementation.
```

Avoid vague descriptions such as `helps with engineering`.

### Technical keywords

Use terms that are likely to appear in transcripts and are as unique as possible. Prefer `PostgreSQL schema`, `Redis cache`, and `billing API` over broad words such as `code` or `system`.

### Common attribution problems

1. **Shared keywords:** two people have the same keywords, so ownership becomes unstable.
2. **Role drift:** a member's real responsibilities changed but the prompt did not.
3. **Conversation versus ownership:** a person discusses a task but is not responsible for delivering it. Add an arbitration rule to clarify this distinction.

### Starter matrix

```markdown
# Member Role Matrix

* **Alex (Project Manager)**
  - Role: Owns scope, schedule, priority, and final decisions.
  - Keywords: roadmap, deadline, priority, cost, sign-off

* **Sam (Backend Engineer)**
  - Role: Owns backend APIs and data systems.
  - Keywords: API, PostgreSQL, Redis, schema, performance
  - Arbitration rule: Assign backend implementation actions to Sam even when another person proposes the idea.

* **Casey (Frontend Engineer)**
  - Role: Owns web UI and client-side integration.
  - Keywords: component, dashboard, form, responsive layout, API integration
```

## 3. Output template

The default template works well for recurring engineering meetings. Change it only when the audience needs different information.

Examples:

- Customer interviews may need Customer Needs, Pain Points, Commitments, and Open Questions.
- Incident reviews may need Impact, Timeline, Root Cause, Corrective Actions, and Owners.
- Executive reports may need a short status, decisions, risks, and escalations.

Before modifying the output structure, define who reads the report, what decisions it supports, and which fields are mandatory.

Example customer-interview structure:

```markdown
# [AI-Generated Title: Customer Interview Summary]

### Customer Needs
- ...

### Pain Points and Context
- ...

### Proposals and Commitments
- ...

### Open Questions
- ...
```

## 4. Validation and iteration

Evaluate a prompt against several representative transcripts:

1. Include a simple meeting with explicit names and owners.
2. Include a meeting with overlapping technical topics.
3. Include a noisy transcript with missing punctuation.
4. Compare output against a human-reviewed reference.
5. Change one prompt section at a time and rerun the same examples.

Suggested success criteria:

- No generic Speaker A/B/C labels.
- Correct owner for at least 90% of explicit action items.
- No invented tasks, dates, or decisions.
- All required headings are present.
- The report is valid English Markdown.

## 5. Troubleshooting

| Problem | Likely cause | Improvement |
| --- | --- | --- |
| Wrong task owner | Overlapping keywords | Add responsibility boundaries and an arbitration rule |
| Missing team member | Weak identity evidence | Add distinctive project and system terms |
| Invented details | Prompt permits inference | Require transcript evidence and explicitly prohibit fabrication |
| Inconsistent layout | Loose output requirements | Provide exact headings and table columns |
| Excessive detail | No length target | Add section limits or bullet-count guidance |

## 6. Model settings

Use a low temperature, typically `0.1` to `0.3`, for stable extraction and reporting. Increase it only when stylistic variety matters more than repeatability. Keep enough output tokens for the full template.

## 7. Checklist

- [ ] The prompt explicitly requests English output.
- [ ] Every team member has a current role definition.
- [ ] Keyword sets are specific and minimally overlapping.
- [ ] Ownership rules distinguish discussion from delivery.
- [ ] Required headings and field order are explicit.
- [ ] The prompt prohibits invented facts.
- [ ] The prompt was tested against several real transcript styles.
- [ ] Results were reviewed for identity, ownership, omissions, and fabrication.

## 8. Use the prompt in ECHONIX AI

1. Open **Prompts**.
2. Select **+ New Custom Prompt**.
3. Enter a descriptive name and paste the complete system prompt.
4. Save it.
5. Open a meeting's **Summary** tab and select the custom prompt.

ECHONIX AI combines the selected system prompt with meeting context and the chosen transcript. The custom prompt should therefore describe behavior and output requirements rather than duplicate the entire transcript.
