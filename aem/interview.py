"""Deterministic validation of interviewer output.

The interviewer model is free-form, so AEM checks that the output actually
looks like the requested interview before it is accepted into an issue.
"""

from __future__ import annotations

import re

from .language import DEFAULT_LANGUAGE, normalize_language


class InterviewValidationError(ValueError):
    """Raised when the interviewer output has the wrong structure."""


_TITLE_PATTERN = re.compile(r"^(#{1,6})\s+(.*)$")
_SPEAKER_PATTERN = re.compile(
    r"^\s*\*\*(?P<name>[^*\n]{1,80}?)(?:\*\*\s*:|\s*:\*\*)\s*"
)
_LIST_PATTERN = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_GENERIC_EXPERTS = frozenset(
    {
        "expert",
        "the expert",
        "interviewer",
        "host",
        "guest",
        "specialist",
        "l'expert",
        "l’expert",
        "expert invité",
        "invite",
        "invité",
        "invitée",
        "intervieweur",
        "intervieweuse",
        "hote",
        "hôte",
        "specialiste",
        "spécialiste",
    }
)
_JOURNALIST_LABELS = frozenset({"journalist", "journaliste"})
_TITLE_MARKERS = {
    "en": ("interview of",),
    "fr": (
        "interview of",
        "entretien avec",
        "entretien de",
        "interview de",
        "interview avec",
    ),
}


def _lines_outside_code(markdown: str) -> list[str]:
    lines: list[str] = []
    in_code = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if not in_code:
            lines.append(line)
    return lines


def validate_interview(
    markdown: str, language: str = DEFAULT_LANGUAGE
) -> None:
    """Validate the required title, intro and dialogue structure.

    Raises:
        InterviewValidationError: if the output is empty, missing a required
            element, contains extra headings, or looks like copied research.
    """
    language = normalize_language(language)
    if not markdown.strip():
        raise InterviewValidationError("The interview output is empty.")

    lines = _lines_outside_code(markdown)

    headings: list[tuple[int, int, str]] = []
    for index, line in enumerate(lines):
        match = _TITLE_PATTERN.match(line.strip())
        if match is not None:
            headings.append(
                (index, len(match.group(1)), match.group(2).strip())
            )

    if not headings:
        raise InterviewValidationError(
            "The interview is missing its level-2 title."
        )
    title_index, title_level, title_text = headings[0]
    if title_level != 2:
        raise InterviewValidationError(
            "The interview title must be a level-2 heading."
        )
    if not any(
        marker in title_text.casefold()
        for marker in _TITLE_MARKERS[language]
    ):
        expected = " or ".join(repr(marker) for marker in _TITLE_MARKERS[language])
        raise InterviewValidationError(
            f"The interview title must contain one of: {expected}."
        )

    intro_heading_seen = False
    for _, level, text in headings[1:]:
        normalized = text.casefold().strip(" :")
        if normalized.startswith(("introduction", "intro")):
            if intro_heading_seen:
                raise InterviewValidationError(
                    "The interview has more than one introduction heading."
                )
            intro_heading_seen = True
            continue
        raise InterviewValidationError(
            "The interview contains an extra heading: "
            f"{text!r}. Only the title and an optional introduction "
            "heading are allowed."
        )

    speakers: list[str] = []
    first_speaker_index: int | None = None
    for index, line in enumerate(lines):
        match = _SPEAKER_PATTERN.match(line)
        if match is None:
            continue
        if first_speaker_index is None:
            first_speaker_index = index
        speakers.append(match.group("name").strip())

    if first_speaker_index is None:
        raise InterviewValidationError(
            "The interview has no bold speaker turns."
        )

    intro_lines = [
        line.strip()
        for line in lines[title_index + 1 : first_speaker_index]
        if line.strip()
        and _TITLE_PATTERN.match(line.strip()) is None
    ]
    if not any(re.search(r"[^\W_]", line, re.UNICODE) for line in intro_lines):
        raise InterviewValidationError(
            "The interview is missing its introduction paragraph."
        )

    for line in lines:
        stripped = line.strip()
        lowered = stripped.casefold()
        if (
            lowered.startswith("source url:")
            or lowered.startswith("**source url:**")
            or "research notes" in lowered
            or "notes de recherche" in lowered
        ):
            raise InterviewValidationError(
                "The interview contains copied research-note markers."
            )
        if _LIST_PATTERN.match(line):
            raise InterviewValidationError(
                "The interview must not contain bullet or numbered lists."
            )

    journalist_count = 0
    expert_count = 0
    for name in speakers:
        normalized = " ".join(name.casefold().split())
        if normalized in _JOURNALIST_LABELS:
            journalist_count += 1
        elif (
            normalized in _GENERIC_EXPERTS
            or normalized.startswith(("expert ", "invité ", "invite "))
        ):
            raise InterviewValidationError(
                f"The generic speaker label {name!r} is not allowed."
            )
        else:
            expert_count += 1

    if journalist_count == 0:
        raise InterviewValidationError(
            "The interview is missing a **Journalist:** or "
            "**Journaliste:** turn."
        )
    if expert_count == 0:
        raise InterviewValidationError(
            "The interview is missing an expert-name speaker turn."
        )
