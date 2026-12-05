from __future__ import annotations

import unittest
from types import SimpleNamespace

from aem.agents import INTERVIEW_OUTPUT_ATTEMPTS, PydanticInterviewer
from aem.interview import InterviewValidationError, validate_interview
from aem.models import ArticleTask, WriteRequest


VALID_INTERVIEW = """\
## Interview of a Rust programmer

Dr. Maya Chen is a systems researcher who repairs old workstations in her
spare time.

**Journalist:** What makes Rust interesting?

**Dr. Maya Chen:** Rust combines performance with compile-time memory safety.
"""

VALID_FRENCH_INTERVIEW = """\
## Entretien avec une programmeuse Rust

Maya Chen est chercheuse en systèmes et répare de vieilles stations de travail
pendant son temps libre.

**Journaliste :** Qu'est-ce qui rend Rust intéressant ?

**Maya Chen :** Rust combine performance et sécurité mémoire à la compilation.
"""


class InterviewValidatorTests(unittest.TestCase):
    def test_valid_interview_passes(self) -> None:
        validate_interview(VALID_INTERVIEW)

    def test_french_interview_passes(self) -> None:
        validate_interview(VALID_FRENCH_INTERVIEW, language="fr")

    def test_french_title_marker_is_rejected_for_english(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(VALID_FRENCH_INTERVIEW, language="en")

    def test_missing_intro_is_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError) as raised:
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "**Journalist:** What makes Rust interesting?\n\n"
                "**Dr. Maya Chen:** Memory safety.\n"
            )
        self.assertIn("introduction", str(raised.exception))

    def test_introduction_heading_is_allowed(self) -> None:
        validate_interview(
            "## Interview of a Rust programmer\n\n"
            "### Introduction\n\n"
            "Dr. Maya Chen is a researcher.\n\n"
            "**Journalist:** Q?\n\n"
            "**Dr. Maya Chen:** A.\n"
        )

    def test_extra_non_intro_heading_is_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "### Background\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Journalist:** Q?\n\n"
                "**Dr. Maya Chen:** A.\n"
            )

    def test_introduction_heading_without_text_is_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "### Introduction\n\n"
                "**Journalist:** Q?\n\n"
                "**Dr. Maya Chen:** A.\n"
            )

    def test_research_echo_is_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError) as raised:
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "### Summary\n\n"
                "**Journalist:** What makes Rust interesting?\n\n"
                "**Dr. Maya Chen:** Memory safety.\n"
            )
        self.assertIn("extra heading", str(raised.exception))

    def test_generic_expert_label_is_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError) as raised:
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Journalist:** What makes Rust interesting?\n\n"
                "**Expert:** Memory safety.\n"
            )
        self.assertIn("generic speaker label", str(raised.exception))

    def test_generic_expert_name_label_is_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError) as raised:
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Journalist:** What makes Rust interesting?\n\n"
                "**Expert Name:** Memory safety.\n"
            )
        self.assertIn("generic speaker label", str(raised.exception))

    def test_missing_journalist_label_is_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Dr. Maya Chen:** Memory safety.\n"
            )

    def test_missing_expert_label_is_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Journalist:** What makes Rust interesting?\n"
            )

    def test_title_must_be_level_two(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "# Interview of a Rust programmer\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Journalist:** Q?\n\n"
                "**Dr. Maya Chen:** A.\n"
            )

    def test_title_must_contain_interview_of(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "## A conversation about Rust\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Journalist:** Q?\n\n"
                "**Dr. Maya Chen:** A.\n"
            )

    def test_research_markers_are_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Journalist:** Q?\n\n"
                "**Dr. Maya Chen:** A.\n\n"
                "Source URL: https://example.com\n"
            )

    def test_bullet_lists_are_rejected(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "- memory safety\n\n"
                "**Journalist:** Q?\n\n"
                "**Dr. Maya Chen:** A.\n"
            )

    def test_speaker_tags_inside_code_are_ignored(self) -> None:
        with self.assertRaises(InterviewValidationError):
            validate_interview(
                "## Interview of a Rust programmer\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "```text\n"
                "**Journalist:** not a speaker\n"
                "**Dr. Maya Chen:** not a speaker\n"
                "```\n"
            )


class _FakeAgent:
    def __init__(self, outputs: list[str]):
        self.outputs = outputs
        self.prompts: list[str] = []

    async def run(self, prompt: str) -> SimpleNamespace:
        self.prompts.append(prompt)
        return SimpleNamespace(output=self.outputs.pop(0))


class InterviewRetryTests(unittest.IsolatedAsyncioTestCase):
    def _request(self) -> WriteRequest:
        return WriteRequest(
            task=ArticleTask(
                position=1,
                topic="Rust",
                keywords=("rust",),
                author_name="it-teacher",
                format_name="interview",
                prompt="prompt",
                author_prompt="A technical writer.",
            )
        )

    def _interviewer(self, outputs: list[str]) -> PydanticInterviewer:
        interviewer = object.__new__(PydanticInterviewer)
        interviewer._display_name = "Interviewer"
        interviewer._to_prompt = lambda request: "same prompt"
        interviewer._postprocess = lambda value: value
        interviewer._empty_error = None
        interviewer._agent = _FakeAgent(outputs)
        return interviewer

    async def test_invalid_interview_is_retried_once(self) -> None:
        bad = (
            "## Interview of a Rust programmer\n\n"
            "**Journalist:** Q?\n\n"
            "**Expert:** A.\n"
        )
        interviewer = self._interviewer([bad, VALID_INTERVIEW])

        result = await interviewer.run(self._request())

        self.assertEqual(result.output, VALID_INTERVIEW)
        self.assertEqual(len(interviewer._agent.prompts), 2)
        self.assertEqual(
            interviewer._agent.prompts[0], interviewer._agent.prompts[1]
        )

    async def test_french_interview_is_accepted_with_request_language(
        self,
    ) -> None:
        interviewer = self._interviewer([VALID_FRENCH_INTERVIEW])
        request = self._request()
        request = WriteRequest(
            task=request.task,
            research=request.research,
            language="fr",
        )

        result = await interviewer.run(request)

        self.assertEqual(result.output, VALID_FRENCH_INTERVIEW)

    async def test_two_invalid_interviews_fail_the_article(self) -> None:
        bad = (
            "## Interview of a Rust programmer\n\n"
            "**Journalist:** Q?\n\n"
            "**Expert:** A.\n"
        )
        interviewer = self._interviewer([bad, bad])

        with self.assertRaises(InterviewValidationError):
            await interviewer.run(self._request())

        self.assertEqual(
            len(interviewer._agent.prompts), INTERVIEW_OUTPUT_ATTEMPTS
        )


if __name__ == "__main__":
    unittest.main()
