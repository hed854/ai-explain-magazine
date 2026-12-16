"""Rich + argparse command line interface for AEM Prototype 1."""

from __future__ import annotations

import argparse
import asyncio
import logging
import shutil
import sys
import tempfile
import webbrowser
from pathlib import Path
from typing import Sequence

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, IntPrompt, Prompt
from rich.table import Table
from rich.text import Text

from . import __version__
from .agents import (
    MapperNotAgent,
    MetadataAgent,
    NotAgent,
    PydanticInterviewer,
    PydanticResearchAgent,
    PydanticWriter,
    concatenate_articles,
)
from .config import Settings
from .db import Database
from .html_magazine import HtmlPublishError, publish_issue_html
from .language import (
    DEFAULT_LANGUAGE,
    SUPPORTED_LANGUAGES,
    language_name,
    normalize_language,
)
from .library import load_authors, load_formats
from .logging_setup import close_logging, configure_logging
from .models import (
    Article,
    ArticleSource,
    Issue,
    MAGAZINE_PROMPT_FILENAME,
    Magazine,
)
from .pipeline import (
    INTERVIEW_FORMAT_NAME,
    ArticleRoute,
    MagazinePipeline,
    MetadataStep,
    PipelineSteps,
    ResearchStep,
    WriteStep,
)
from .self_check import (
    CheckStatus,
    check_lm_studio,
    run_self_check,
)
from .sources import (
    SourceSheetError,
    build_source_template,
    edit_file_in_editor,
    parse_sources_sheet,
)
from .storage import remove_tree, slugify, unique_slug


class CliError(Exception):
    """A user-facing CLI error."""


# -- shared helpers --------------------------------------------------------


def _open_app() -> tuple[Settings, Database]:
    settings = Settings.from_env()
    settings.ensure_layout()
    return settings, Database(settings.db_path)


def _require_magazines(db: Database) -> list[Magazine]:
    magazines = db.list_magazines()
    if not magazines:
        raise CliError(
            "No magazines yet. Create one first with: aem new magazine"
        )
    return magazines


def _print_magazine_panel(
    magazine: Magazine, console: Console, issue_count: int
) -> None:
    """Make the magazine the CLI is working on unmistakable."""
    prompt = magazine.read_prompt()
    body = Text()
    body.append("Name        ", style="dim")
    body.append(magazine.name, style="bold cyan")
    body.append("\nLanguage    ", style="dim")
    body.append(magazine.language_name)
    body.append("\nDirectory   ", style="dim")
    body.append(str(magazine.directory))
    body.append("\nPrompt file ", style="dim")
    body.append(str(magazine.prompt_path))
    body.append("\nIssues      ", style="dim")
    body.append(str(issue_count))
    body.append("\n\nEditorial prompt\n", style="dim")
    if prompt:
        body.append(prompt)
    else:
        body.append("(empty - edit the prompt file)", style="dim")
    console.print(
        Panel(
            body,
            title="Current magazine",
            border_style="cyan",
            padding=(0, 1),
        )
    )


def _choose_magazine(db: Database, console: Console) -> Magazine:
    magazines = _require_magazines(db)
    if len(magazines) == 1:
        magazine = magazines[0]
    else:
        names = [item.name for item in magazines]
        name = Prompt.ask("Magazine", choices=names, console=console)
        magazine = next(
            item for item in magazines if item.name == name
        )
    _print_magazine_panel(
        magazine, console, db.count_issues(magazine.id)
    )
    return magazine


def _choose_issue(
    db: Database, magazine: Magazine, console: Console
) -> Issue:
    issues = db.list_issues(magazine.id)
    if not issues:
        raise CliError(
            f"Magazine {magazine.name!r} has no issues yet. "
            "Create one with: aem new issue"
        )
    if len(issues) == 1:
        console.print(
            Text.assemble(("Issue: ", "dim"), f"#{issues[0].number}")
        )
        return issues[0]
    choices = [str(issue.number) for issue in issues]
    raw = Prompt.ask("Issue number", choices=choices, console=console)
    return next(issue for issue in issues if str(issue.number) == raw)


def _sources_label(article: Article) -> str:
    parts: list[str] = []
    if article.input_keywords:
        parts.append("keywords: " + ", ".join(article.input_keywords))
    if article.input_urls:
        parts.append("urls: " + ", ".join(article.input_urls))
    return " | ".join(parts) if parts else "none"


def _status_cell(status: str) -> Text:
    styles = {
        "draft": "dim",
        "generating": "yellow",
        "generated": "green",
        "failed": "red",
    }
    return Text(status, style=styles.get(status, ""))


def _html_cell(issue: Issue) -> Text:
    if issue.html_path.is_file():
        return Text("yes", style="green")
    return Text("no", style="dim")


def _check_status_cell(status: CheckStatus) -> Text:
    labels = {
        CheckStatus.OK: ("PASS", "green"),
        CheckStatus.WARNING: ("WARN", "yellow"),
        CheckStatus.ERROR: ("FAIL", "bold red"),
    }
    label, style = labels[status]
    return Text(label, style=style)


def _preflight_lm_studio(
    settings: Settings,
    console: Console,
    logger: logging.Logger,
    timeout: float | None = None,
) -> bool:
    """Fail fast when the LM Studio endpoint configured in .env is unusable."""
    results = check_lm_studio(settings, timeout=timeout)
    errors = [
        result for result in results if result.status is CheckStatus.ERROR
    ]
    warnings = [
        result for result in results if result.status is CheckStatus.WARNING
    ]

    if errors:
        body = Text()
        for result in errors:
            body.append(f"{result.name}: ", style="bold red")
            body.append(f"{result.detail}\n")
        body.append(
            "\nStart LM Studio and enable its local server, or fix "
            "AEM_BASE_URL / AEM_API_KEY in .env.",
            style="dim",
        )
        console.print(
            Panel(
                body,
                title="LM Studio self-check failed",
                border_style="red",
            )
        )
        logger.error(
            "LM Studio self-check failed: %s",
            "; ".join(f"{result.name}: {result.detail}" for result in errors),
        )
        return False

    logger.debug("LM Studio reachable at %s", settings.base_url)

    if warnings:
        body = Text()
        for result in warnings:
            body.append(f"{result.name}: ", style="bold yellow")
            body.append(f"{result.detail}\n")
        console.print(
            Panel(
                body,
                title="LM Studio warnings",
                border_style="yellow",
            )
        )
        for warning in warnings:
            logger.warning("%s: %s", warning.name, warning.detail)
    else:
        console.print(
            Text(
                f"LM Studio reachable at {settings.base_url}",
                style="green",
            )
        )
    return True


# -- self-check ------------------------------------------------------------


def cmd_self_check(args: argparse.Namespace, console: Console) -> int:
    settings = Settings.from_env()
    timeout = getattr(args, "timeout", None)
    if timeout is not None and timeout <= 0:
        raise CliError("--timeout must be greater than zero.")

    report = run_self_check(settings, timeout=timeout)

    config_body = Text()
    config_body.append("Base URL      ", style="dim")
    config_body.append(settings.base_url)
    config_body.append("\nAPI key       ", style="dim")
    config_body.append("set" if settings.api_key else "not set")
    config_body.append("\nInterviewer   ", style="dim")
    config_body.append(settings.interviewer_model)
    config_body.append("\nWriter model  ", style="dim")
    config_body.append(settings.writer_model)
    config_body.append("\nMetadata      ", style="dim")
    config_body.append(settings.metadata_model)
    config_body.append("\nResearch      ", style="dim")
    config_body.append(settings.research_model)
    config_body.append("\nLog level     ", style="dim")
    config_body.append(logging.getLevelName(settings.log_level))
    config_body.append("\nData dir      ", style="dim")
    config_body.append(str(settings.data_dir))
    config_body.append("\nAuthors dir   ", style="dim")
    config_body.append(str(settings.authors_dir))
    config_body.append("\nFormats dir   ", style="dim")
    config_body.append(str(settings.formats_dir))
    console.print(
        Panel(
            config_body,
            title="Self-check configuration (.env)",
            border_style="cyan",
            padding=(0, 1),
        )
    )

    table = Table(
        title="Self-check results",
        header_style="bold cyan",
        show_lines=False,
    )
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail", overflow="fold")
    for result in report.results:
        table.add_row(
            Text(result.name),
            _check_status_cell(result.status),
            Text(result.detail),
        )
    console.print(table)

    error_count = len(report.errors)
    warning_count = len(report.warnings)
    if error_count:
        console.print(
            Panel(
                Text(
                    f"Self-check failed: {error_count} error(s), "
                    f"{warning_count} warning(s)."
                ),
                title="Self-check",
                border_style="red",
            )
        )
        return 1
    if warning_count:
        console.print(
            Panel(
                Text(
                    f"Self-check passed with {warning_count} warning(s)."
                ),
                title="Self-check",
                border_style="yellow",
            )
        )
        return 0
    console.print(
        Panel(
            Text("All checks passed."),
            title="Self-check",
            border_style="green",
        )
    )
    return 0


# -- new -------------------------------------------------------------------


def cmd_new_magazine(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        name = Prompt.ask("Magazine name", console=console).strip()
        if not name:
            raise CliError("The magazine name cannot be empty.")
        if db.find_magazine(name) is not None:
            raise CliError(f"A magazine named {name!r} already exists.")

        requested_language = getattr(args, "language", None)
        if requested_language is None:
            requested_language = Prompt.ask(
                "Language",
                choices=["english", "french"],
                default="english",
                console=console,
            )
        try:
            language = normalize_language(requested_language)
        except ValueError as exc:
            raise CliError(str(exc)) from exc

        slug = unique_slug(
            slugify(name),
            lambda candidate: db.slug_exists(candidate)
            or (settings.library_dir / candidate).exists(),
        )
        directory = settings.library_dir / slug
        if directory.exists():
            raise CliError(f"Directory already exists: {directory}")

        directory.mkdir(parents=True)
        prompt_path = directory / MAGAZINE_PROMPT_FILENAME
        prompt_path.write_text("", encoding="utf-8")
        try:
            magazine = db.create_magazine(
                name, slug, directory, language=language
            )
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise

        console.print(
            Panel(
                Text(
                    f"Magazine {magazine.name!r} created.\n"
                    f"Language: {magazine.language_name}\n"
                    f"Directory: {magazine.directory}\n"
                    f"Editorial prompt: {magazine.prompt_path}\n\n"
                    "Edit the prompt file directly; the CLI never modifies it."
                ),
                title="New magazine",
                border_style="green",
            )
        )
        return 0
    finally:
        db.close()


def _read_sources_file(raw: str) -> str:
    if raw == "-":
        return sys.stdin.read()
    path = Path(raw)
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CliError(f"Sources file {path} must be encoded as UTF-8.") from exc
    except OSError as exc:
        raise CliError(f"Cannot read sources file {path}: {exc}") from exc


def _read_edited_sheet(path: Path) -> list[ArticleSource]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceSheetError(
            "The sources sheet must be saved as UTF-8."
        ) from exc
    except OSError as exc:
        raise SourceSheetError(
            f"Cannot read the sources sheet: {exc}"
        ) from exc
    return parse_sources_sheet(text)


def _print_sources_table(
    sources: list[ArticleSource], console: Console
) -> None:
    table = Table(title="Issue sources")
    table.add_column("#", justify="right", style="bold cyan", no_wrap=True)
    table.add_column("Keywords", overflow="fold")
    table.add_column("URLs", overflow="fold")
    for index, source in enumerate(sources, start=1):
        keywords = (
            Text(", ".join(source.keywords))
            if source.keywords
            else Text("none", style="dim")
        )
        urls = (
            Text("\n".join(source.urls))
            if source.urls
            else Text("none", style="dim")
        )
        table.add_row(str(index), keywords, urls)
    console.print(table)


def _collect_sources_with_editor(
    console: Console, article_count: int
) -> list[ArticleSource] | None:
    with tempfile.TemporaryDirectory(prefix="aem-sources-") as temp_dir:
        path = Path(temp_dir) / "sources.yaml"
        try:
            path.write_text(
                build_source_template(article_count),
                encoding="utf-8",
                newline="\n",
            )
        except OSError as exc:
            raise CliError(
                f"Cannot prepare the sources sheet: {exc}"
            ) from exc

        while True:
            console.print(
                "[dim]Opening the sources sheet in your editor. "
                "Save and close it to continue.[/]"
            )
            try:
                edit_file_in_editor(path)
                sources = _read_edited_sheet(path)
            except SourceSheetError as exc:
                console.print(
                    Panel(
                        Text(str(exc)),
                        title="Sources sheet error",
                        border_style="red",
                    )
                )
                action = Prompt.ask(
                    "Edit the sources sheet?",
                    choices=["edit", "abort"],
                    default="edit",
                    console=console,
                )
                if action == "abort":
                    return None
                continue

            _print_sources_table(sources, console)
            action = Prompt.ask(
                "Create this issue?",
                choices=["yes", "no", "edit"],
                default="yes",
                console=console,
            )
            if action == "edit":
                continue
            if action == "no":
                return None
            return sources


def _create_issue(
    db: Database, magazine: Magazine, sources: list[ArticleSource]
) -> Issue:
    number = db.next_issue_number(magazine.id)
    directory = magazine.directory / f"{number:03d}"
    directory.mkdir(parents=True, exist_ok=True)
    return db.create_issue(magazine.id, number, directory, sources)


def cmd_new_issue(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        magazine = _choose_magazine(db, console)
        sources_file = getattr(args, "sources_file", None)
        if sources_file is not None:
            text = _read_sources_file(sources_file)
            try:
                sources = parse_sources_sheet(text)
            except SourceSheetError as exc:
                raise CliError(f"Invalid sources file: {exc}") from exc
        else:
            count = IntPrompt.ask(
                "Number of articles", default=2, console=console
            )
            if count < 1:
                raise CliError("An issue needs at least one article.")
            sources = _collect_sources_with_editor(console, count)
            if sources is None:
                console.print("[dim]No issue created.[/]")
                return 0

        issue = _create_issue(db, magazine, sources)

        console.print(
            Panel(
                Text(
                    f"Issue #{issue.number} created for {magazine.name!r}.\n"
                    f"Working directory: {issue.directory}\n"
                    f"Status: {issue.status}\n\n"
                    "Generate it with: aem generate issue"
                ),
                title="New issue",
                border_style="green",
            )
        )
        return 0
    finally:
        db.close()


# -- list ------------------------------------------------------------------


def cmd_list_magazines(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        magazines = db.list_magazines()
        if not magazines:
            console.print(
                "No magazines yet. Create one with: aem new magazine"
            )
            return 0

        table = Table(
            title="Magazines", show_lines=True, header_style="bold cyan"
        )
        table.add_column("Name", style="bold")
        table.add_column("Language")
        table.add_column("Prompt file", overflow="fold")
        table.add_column("Prompt", overflow="fold")
        for magazine in magazines:
            prompt = magazine.read_prompt()
            table.add_row(
                Text(magazine.name),
                Text(magazine.language_name),
                Text(str(magazine.prompt_path)),
                Text(
                    prompt if prompt else "(empty - edit the prompt file)",
                    style="" if prompt else "dim",
                ),
            )
        console.print(table)
        return 0
    finally:
        db.close()


def cmd_list_issues(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        magazine = _choose_magazine(db, console)
        issues = db.list_issues(magazine.id)
        if not issues:
            console.print(
                f"Magazine {magazine.name!r} has no issues yet. "
                "Create one with: aem new issue"
            )
            return 0

        table = Table(
            title=Text(f"{magazine.name} - issues"),
            show_lines=True,
            header_style="bold cyan",
        )
        table.add_column("#", justify="right")
        table.add_column("Title")
        table.add_column("Status")
        table.add_column("HTML", justify="center")
        table.add_column("Working directory", overflow="fold")
        table.add_column("Articles & sources", overflow="fold")

        for issue in issues:
            articles = db.list_articles(issue.id)
            details: list[str] = []
            for article in articles:
                details.append(
                    f"{article.position}. {_sources_label(article)}\n"
                    f"   author: {article.author_name or '-'} | "
                    f"format: {article.format_name or '-'}"
                )
            table.add_row(
                str(issue.number),
                Text(issue.title or "-", style="" if issue.title else "dim"),
                _status_cell(issue.status),
                _html_cell(issue),
                Text(str(issue.directory)),
                Text("\n".join(details) if details else "(none)"),
            )
        console.print(table)
        return 0
    finally:
        db.close()


def cmd_list_authors(args: argparse.Namespace, console: Console) -> int:
    settings = Settings.from_env()
    settings.ensure_layout()
    try:
        language = normalize_language(
            getattr(args, "language", None) or DEFAULT_LANGUAGE
        )
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    authors = load_authors(settings.authors_dir, language=language)
    if not authors:
        console.print(
            f"No author prompts found in {settings.authors_dir}. "
            "Add Markdown or text files there (filename = author name)."
        )
        return 0

    table = Table(
        title=Text(
            f"Author prompts ({settings.authors_dir}, "
            f"{language_name(language)})"
        ),
        show_lines=True,
        header_style="bold cyan",
    )
    table.add_column("Name", style="bold")
    table.add_column("Prompt", overflow="fold")
    for author in authors.values():
        table.add_row(Text(author.name), Text(author.prompt))
    console.print(table)
    return 0


def cmd_list_formats(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        try:
            language = normalize_language(
                getattr(args, "language", None) or DEFAULT_LANGUAGE
            )
        except ValueError as exc:
            raise CliError(str(exc)) from exc
        formats = load_formats(settings.formats_dir, language=language)
        if not formats:
            console.print(
                f"No format prompts found in {settings.formats_dir}. "
                "Add Markdown or text files there (filename = format name)."
            )
            return 0

        disabled = db.list_disabled_formats()
        disabled_by_key = {
            name.casefold(): (name, disabled_at)
            for name, disabled_at in disabled.items()
        }
        format_keys = {item.name.casefold() for item in formats.values()}

        table = Table(
            title=Text(
                f"Article format prompts ({settings.formats_dir}, "
                f"{language_name(language)})"
            ),
            show_lines=True,
            header_style="bold cyan",
        )
        table.add_column("Name", style="bold")
        table.add_column("Status")
        table.add_column("Disabled at", overflow="fold")
        table.add_column("Prompt", overflow="fold")
        for article_format in formats.values():
            key = article_format.name.casefold()
            if key in disabled_by_key:
                status = Text("disabled", style="yellow")
                disabled_at = Text(disabled_by_key[key][1])
            else:
                status = Text("enabled", style="green")
                disabled_at = Text("-", style="dim")
            table.add_row(
                Text(article_format.name),
                status,
                disabled_at,
                Text(article_format.prompt),
            )
        console.print(table)

        missing = sorted(
            (
                name
                for key, (name, _) in disabled_by_key.items()
                if key not in format_keys
            ),
            key=str.casefold,
        )
        if missing:
            console.print(
                Text(
                    "Disabled entries with no current prompt file: "
                    + ", ".join(missing),
                    style="dim",
                )
            )
        return 0
    finally:
        db.close()


# -- enable / disable formats ----------------------------------------------


def _resolve_format_name(
    requested: str | None,
    choices: list[str],
    prompt: str,
    console: Console,
) -> str:
    if requested is None:
        return Prompt.ask(prompt, choices=choices, console=console)
    match = next(
        (
            name
            for name in choices
            if name.casefold() == requested.casefold()
        ),
        None,
    )
    if match is None:
        raise CliError(
            f"Format {requested!r} is not in the current list of choices."
        )
    return match


def cmd_disable_format(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        formats = load_formats(settings.formats_dir)
        if not formats:
            raise CliError(
                f"No format prompts found in {settings.formats_dir}."
            )
        disabled = {
            name.casefold() for name in db.disabled_format_names()
        }
        enabled = [
            item.name
            for item in formats.values()
            if item.name.casefold() not in disabled
        ]
        if not enabled:
            console.print("All formats are already disabled.")
            return 0

        name = _resolve_format_name(
            getattr(args, "name", None),
            enabled,
            "Format to disable",
            console,
        )
        db.disable_format(name)
        console.print(
            Panel(
                Text(
                    f"Format {name!r} is now disabled.\n\n"
                    "The mapper will not draw it for any magazine. "
                    "Use `python -m aem enable format` to restore it."
                ),
                title="Format disabled",
                border_style="yellow",
            )
        )
        return 0
    finally:
        db.close()


def cmd_enable_format(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        disabled = db.list_disabled_formats()
        if not disabled:
            console.print("No formats are currently disabled.")
            return 0

        names = sorted(disabled, key=str.casefold)
        name = _resolve_format_name(
            getattr(args, "name", None),
            names,
            "Format to enable",
            console,
        )
        db.enable_format(name)
        console.print(
            Panel(
                Text(
                    f"Format {name!r} is enabled again.\n\n"
                    "The mapper can draw it for future generation runs."
                ),
                title="Format enabled",
                border_style="green",
            )
        )
        return 0
    finally:
        db.close()


# -- delete ----------------------------------------------------------------


def cmd_delete_magazine(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        magazine = _choose_magazine(db, console)
        issue_count = db.count_issues(magazine.id)
        console.print(
            Panel(
                Text(
                    f"You are about to permanently delete magazine "
                    f"{magazine.name!r}.\n\n"
                    f"This will delete {issue_count} issue(s) from the "
                    f"database and remove the whole directory:\n"
                    f"{magazine.directory}\n\n"
                    "The generated Markdown files will be lost. "
                    "This cannot be undone."
                ),
                title="WARNING - DELETE MAGAZINE",
                border_style="bold red",
            )
        )
        if not Confirm.ask(
            "Delete this magazine and all its issues?", default=False
        ):
            console.print("Cancelled.")
            return 0

        remove_tree(magazine.directory, settings.library_dir)
        db.delete_magazine(magazine.id)
        console.print(f"Magazine {magazine.name!r} deleted.")
        return 0
    finally:
        db.close()


def cmd_delete_issue(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    try:
        magazine = _choose_magazine(db, console)
        issue = _choose_issue(db, magazine, console)
        console.print(
            Panel(
                Text(
                    f"You are about to permanently delete issue "
                    f"#{issue.number} of {magazine.name!r}.\n\n"
                    f"Database rows and this working directory will be "
                    f"removed:\n{issue.directory}\n\n"
                    "The generated Markdown file will be lost. "
                    "This cannot be undone."
                ),
                title="WARNING - DELETE ISSUE",
                border_style="bold red",
            )
        )
        if not Confirm.ask("Delete this issue?", default=False):
            console.print("Cancelled.")
            return 0

        remove_tree(issue.directory, settings.library_dir)
        db.delete_issue(issue.id)
        console.print(f"Issue #{issue.number} deleted.")
        return 0
    finally:
        db.close()


# -- generate --------------------------------------------------------------


def cmd_generate_issue(args: argparse.Namespace, console: Console) -> int:
    settings, db = _open_app()
    dry_run = bool(getattr(args, "dry_run", False))
    skip_check = bool(getattr(args, "skip_check", False))
    logger: logging.Logger | None = None
    try:
        magazine = _choose_magazine(db, console)
        issue = _choose_issue(db, magazine, console)

        authors = load_authors(
            settings.authors_dir, language=magazine.language
        )
        formats = load_formats(
            settings.formats_dir, language=magazine.language
        )
        if not authors:
            raise CliError(
                f"No author prompts found in {settings.authors_dir}. "
                "Add at least one non-empty prompt file."
            )
        if not formats:
            raise CliError(
                f"No format prompts found in {settings.formats_dir}. "
                "Add at least one non-empty prompt file."
            )

        if not dry_run and issue.status == "generated":
            if not Confirm.ask(
                f"Issue #{issue.number} is already generated. "
                "Regenerate and overwrite its Markdown file?",
                default=False,
            ):
                console.print("Cancelled.")
                return 0

        logger = configure_logging(
            None if dry_run else issue.log_path,
            console,
            level=settings.log_level,
        )
        if not dry_run:
            logger.info(
                "Generation timeout: %ss per attempt, %d retry(ies)",
                settings.generation_timeout,
                settings.generation_retries,
            )
            logger.info(
                "Magazine language: %s", magazine.language_name
            )
        if not skip_check and not dry_run:
            if not _preflight_lm_studio(settings, console, logger):
                return 1

        writer = PydanticWriter(settings)
        interviewer = PydanticInterviewer(settings)
        metadata_agent = MetadataAgent(settings, db)
        article_steps = []
        if not dry_run:
            article_steps.append(
                ResearchStep(PydanticResearchAgent(settings))
            )
        article_steps.extend(
            [
                WriteStep(
                    routes=(
                        ArticleRoute(
                            interviewer,
                            frozenset({INTERVIEW_FORMAT_NAME}),
                        ),
                        ArticleRoute(writer),
                    )
                ),
                MetadataStep(metadata_agent),
            ]
        )
        steps = PipelineSteps(
            mapper=MapperNotAgent(),
            article_steps=tuple(article_steps),
            reducer=NotAgent(concatenate_articles, name="reducer"),
        )
        pipeline = MagazinePipeline(
            db,
            authors,
            formats,
            steps,
            logger=logger,
        )

        try:
            if dry_run:
                with console.status(
                    "[cyan]Mapper agent: planning article prompts...[/]"
                ) as status:
                    result = asyncio.run(
                        pipeline.dry_run(
                            magazine, issue, progress=status.update
                        )
                    )
            else:
                with console.status(
                    "[cyan]Generating issue...[/]"
                ) as status:
                    result = asyncio.run(
                        pipeline.generate(
                            magazine, issue, progress=status.update
                        )
                    )
        except Exception as exc:
            logger.exception("Generation failed")
            console.print(
                Panel(
                    Text(f"{type(exc).__name__}: {exc}"),
                    title="Generation failed",
                    border_style="red",
                )
            )
            if not dry_run:
                console.print(
                    Text(f"See the log file: {issue.log_path}", style="dim")
                )
            return 1

        if dry_run:
            console.print()
            console.print(
                Panel(
                    Text(result.title),
                    title=f"Mapper plan - issue #{issue.number}",
                    border_style="cyan",
                )
            )
            for preview in result.prompts:
                body = Text()
                body.append("Topic   ", style="dim")
                body.append(preview.topic)
                body.append("\nAuthor  ", style="dim")
                body.append(preview.author_name)
                body.append("\nFormat  ", style="dim")
                body.append(preview.format_name)
                body.append("\n\n")
                body.append(preview.prompt)
                console.print(
                    Panel(
                        body,
                        title=Text(f"Article {preview.position}"),
                        border_style="blue",
                    )
                )
            console.print(
                "[dim]Dry run complete: no file and no database change.[/]"
            )
            return 0

        console.print(
            Panel(
                Text(
                    f"Issue #{result.issue.number}: {result.title}\n"
                    f"Markdown: {result.markdown_path}\n"
                    f"Log: {issue.log_path}"
                ),
                title="Generation complete",
                border_style="green",
            )
        )
        console.print(
            "[dim]Build the HTML edition with: "
            "python -m aem generate html[/]"
        )
        return 0
    finally:
        if logger is not None:
            close_logging(logger)
        db.close()


def cmd_generate_html(args: argparse.Namespace, console: Console) -> int:
    """Build the HTML5 edition from an existing Markdown issue (no model calls)."""
    settings, db = _open_app()
    logger = configure_logging(None, console, level=settings.log_level)
    try:
        magazine = _choose_magazine(db, console)
        issue = _choose_issue(db, magazine, console)
        if not issue.markdown_path.is_file():
            raise CliError(
                f"No Markdown issue found at {issue.markdown_path}. "
                "Generate the issue first with: python -m aem generate issue"
            )

        use_images = not bool(getattr(args, "no_images", False))
        refresh_images = bool(getattr(args, "refresh_images", False))
        cover_query = getattr(args, "cover_query", None)
        with console.status(
            "[cyan]Building the HTML edition...[/]"
        ) as status:
            status.update("[cyan]Layout, images and credits...[/]")
            result = publish_issue_html(
                settings=settings,
                db=db,
                magazine=magazine,
                issue=issue,
                use_images=use_images,
                refresh_images=refresh_images,
                cover_query=cover_query,
            )

        image_label = (
            f"{result.visual_count} image(s)"
            if use_images
            else "local images/placeholders only"
        )
        console.print(
            Panel(
                Text(
                    f"Issue #{issue.number}: {issue.title or magazine.name}\n"
                    f"HTML: {result.html_path}\n"
                    f"Assets: {result.assets_dir}\n"
                    f"Content: {result.article_count} article(s), "
                    f"{image_label}"
                ),
                title="HTML edition published",
                border_style="green",
            )
        )
        if getattr(args, "open", False):
            try:
                webbrowser.open(result.html_path.resolve().as_uri())
            except Exception as exc:
                logger.warning("Could not open the browser: %s", exc)
        return 0
    except HtmlPublishError as exc:
        raise CliError(str(exc)) from exc
    finally:
        close_logging(logger)
        db.close()


# -- entry point -----------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aem",
        description=(
            "AEM Prototype 1 - local-first markdown magazine generator."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    new = commands.add_parser("new", help="Create a magazine or an issue.")
    new_commands = new.add_subparsers(dest="object", required=True)
    new_magazine = new_commands.add_parser(
        "magazine", help="Create a magazine and its blank prompt file."
    )
    new_magazine.add_argument(
        "--language",
        default=None,
        help=(
            "Magazine language: "
            + " or ".join(SUPPORTED_LANGUAGES)
            + ". Omit for interactive selection (default: en)."
        ),
    )
    new_magazine.set_defaults(handler=cmd_new_magazine)
    new_issue = new_commands.add_parser(
        "issue", help="Create an issue with sources for each article."
    )
    new_issue.add_argument(
        "--sources-file",
        metavar="PATH",
        default=None,
        help=(
            "Read issue sources from a YAML file and skip the editor and "
            "review table. Use '-' to read from standard input."
        ),
    )
    new_issue.set_defaults(handler=cmd_new_issue)

    list_command = commands.add_parser("list", help="List stored data.")
    list_commands = list_command.add_subparsers(
        dest="object", required=True
    )
    list_magazines = list_commands.add_parser(
        "magazines", help="List magazines and their editorial prompts."
    )
    list_magazines.set_defaults(handler=cmd_list_magazines)
    list_issues = list_commands.add_parser(
        "issues", help="List issues, sources, authors and formats."
    )
    list_issues.set_defaults(handler=cmd_list_issues)
    list_authors = list_commands.add_parser(
        "authors", help="List author prompts."
    )
    list_authors.add_argument(
        "--language",
        default=None,
        help=(
            "Show the catalog for a language: "
            + " or ".join(SUPPORTED_LANGUAGES)
            + " (default: en)."
        ),
    )
    list_authors.set_defaults(handler=cmd_list_authors)
    list_formats = list_commands.add_parser(
        "formats", help="List article format prompts."
    )
    list_formats.add_argument(
        "--language",
        default=None,
        help=(
            "Show the catalog for a language: "
            + " or ".join(SUPPORTED_LANGUAGES)
            + " (default: en)."
        ),
    )
    list_formats.set_defaults(handler=cmd_list_formats)

    delete = commands.add_parser("delete", help="Delete stored data.")
    delete_commands = delete.add_subparsers(dest="object", required=True)
    delete_magazine = delete_commands.add_parser(
        "magazine", help="Delete a magazine, its issues and its directory."
    )
    delete_magazine.set_defaults(handler=cmd_delete_magazine)
    delete_issue = delete_commands.add_parser(
        "issue", help="Delete an issue from the database and the filesystem."
    )
    delete_issue.set_defaults(handler=cmd_delete_issue)

    disable = commands.add_parser(
        "disable", help="Temporarily disable a catalog entry."
    )
    disable_commands = disable.add_subparsers(
        dest="object", required=True
    )
    disable_format = disable_commands.add_parser(
        "format",
        help="Disable an article format for mapper draws.",
    )
    disable_format.add_argument(
        "--name",
        default=None,
        help="Format name; omit for interactive selection.",
    )
    disable_format.set_defaults(handler=cmd_disable_format)

    enable = commands.add_parser(
        "enable", help="Re-enable a temporarily disabled catalog entry."
    )
    enable_commands = enable.add_subparsers(
        dest="object", required=True
    )
    enable_format = enable_commands.add_parser(
        "format",
        help="Enable a disabled article format for mapper draws.",
    )
    enable_format.add_argument(
        "--name",
        default=None,
        help="Format name; omit for interactive selection.",
    )
    enable_format.set_defaults(handler=cmd_enable_format)

    generate = commands.add_parser(
        "generate", help="Run the agent pipeline."
    )
    generate_commands = generate.add_subparsers(
        dest="object", required=True
    )
    generate_issue = generate_commands.add_parser(
        "issue", help="Generate an issue (or print prompts with --dry-run)."
    )
    generate_issue.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Only run the mapper and print the consolidated article prompts; "
            "write no file and change nothing in the database."
        ),
    )
    generate_issue.add_argument(
        "--skip-check",
        action="store_true",
        help="Skip the LM Studio reachability preflight.",
    )
    generate_issue.set_defaults(handler=cmd_generate_issue)

    generate_html = generate_commands.add_parser(
        "html",
        help="Build the HTML5 edition of an existing issue.",
    )
    generate_html.add_argument(
        "--no-images",
        action="store_true",
        help=(
            "Do not query Unsplash; use local assets/ overrides or "
            "designed placeholders."
        ),
    )
    generate_html.add_argument(
        "--refresh-images",
        action="store_true",
        help="Search Unsplash again instead of reusing credits.json.",
    )
    generate_html.add_argument(
        "--cover-query",
        default=None,
        help="Override the automatic Unsplash search for the cover.",
    )
    generate_html.add_argument(
        "--open",
        action="store_true",
        help="Open the generated HTML edition in the default browser.",
    )
    generate_html.set_defaults(handler=cmd_generate_html)

    self_check = commands.add_parser(
        "self-check",
        help="Check .env, LM Studio, prompt catalogs and the database.",
    )
    self_check.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=(
            "LM Studio request timeout in seconds "
            "(default: AEM_CHECK_TIMEOUT or 5)."
        ),
    )
    self_check.set_defaults(handler=cmd_self_check)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    console = Console()
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 2
    try:
        return int(handler(args, console))
    except CliError as exc:
        console.print(
            Panel(Text(str(exc)), title="Error", border_style="red")
        )
        return 1
    except KeyboardInterrupt:
        console.print("\n[dim]Cancelled.[/]")
        return 130
    except Exception as exc:  # pragma: no cover - defensive CLI guard
        console.print(
            Panel(
                Text(f"{type(exc).__name__}: {exc}"),
                title="Unexpected error",
                border_style="red",
            )
        )
        return 1
