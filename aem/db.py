"""SQLite storage and migration handling."""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from .language import DEFAULT_LANGUAGE, normalize_language
from .models import (
    Article,
    ArticleMetadata,
    ArticlePlanUpdate,
    ArticleSource,
    AuthorProfile,
    Issue,
    Magazine,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="initial schema",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS magazines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                slug TEXT NOT NULL UNIQUE,
                directory TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS issues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                magazine_id INTEGER NOT NULL
                    REFERENCES magazines(id) ON DELETE CASCADE,
                number INTEGER NOT NULL CHECK (number > 0),
                directory TEXT NOT NULL,
                title TEXT,
                status TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'generating', 'generated', 'failed')),
                created_at TEXT NOT NULL,
                generated_at TEXT,
                UNIQUE (magazine_id, number)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id INTEGER NOT NULL
                    REFERENCES issues(id) ON DELETE CASCADE,
                position INTEGER NOT NULL CHECK (position > 0),
                input_keywords TEXT NOT NULL DEFAULT '[]',
                input_urls TEXT NOT NULL DEFAULT '[]',
                topic TEXT NOT NULL DEFAULT '',
                keywords TEXT NOT NULL DEFAULT '[]',
                author_name TEXT,
                format_name TEXT,
                prompt TEXT NOT NULL DEFAULT '',
                UNIQUE (issue_id, position)
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_issues_magazine
                ON issues(magazine_id, number)
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_articles_issue
                ON articles(issue_id, position)
            """,
        ),
    ),
    Migration(
        version=2,
        name="author profiles and article metadata",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS author_profiles (
                author_key TEXT PRIMARY KEY,
                display_name TEXT NOT NULL UNIQUE,
                blurb TEXT NOT NULL,
                prompt_hash TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS article_metadata (
                article_id INTEGER PRIMARY KEY
                    REFERENCES articles(id) ON DELETE CASCADE,
                title TEXT NOT NULL DEFAULT '',
                subtitle TEXT NOT NULL DEFAULT '',
                lead TEXT NOT NULL DEFAULT '',
                author_display_name TEXT NOT NULL DEFAULT '',
                author_blurb TEXT NOT NULL DEFAULT '',
                generated_at TEXT NOT NULL
            )
            """,
        ),
    ),
    Migration(
        version=3,
        name="author sex and portraits",
        statements=(
            """
            ALTER TABLE author_profiles
                ADD COLUMN sex TEXT NOT NULL DEFAULT ''
            """,
            """
            ALTER TABLE author_profiles
                ADD COLUMN portrait TEXT NOT NULL DEFAULT ''
            """,
            """
            ALTER TABLE article_metadata
                ADD COLUMN author_portrait TEXT NOT NULL DEFAULT ''
            """,
        ),
    ),
    Migration(
        version=4,
        name="disabled formats",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS disabled_formats (
                name TEXT PRIMARY KEY COLLATE NOCASE,
                disabled_at TEXT NOT NULL
            )
            """,
        ),
    ),
    Migration(
        version=5,
        name="magazine language",
        statements=(
            """
            ALTER TABLE magazines
                ADD COLUMN language TEXT NOT NULL DEFAULT 'en'
            """,
        ),
    ),
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _loads_list(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return ()
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value)


class Database:
    """Thin synchronous SQLite wrapper used by the CLI and the pipeline."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- migrations --------------------------------------------------------

    @property
    def schema_version(self) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations"
        ).fetchone()
        return int(row["version"])

    def _migrate(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()
        applied = {
            int(row["version"])
            for row in self._conn.execute("SELECT version FROM schema_migrations")
        }
        for migration in MIGRATIONS:
            if migration.version in applied:
                continue
            logger.debug(
                "Applying migration %d: %s", migration.version, migration.name
            )
            with self._conn:
                for statement in migration.statements:
                    self._conn.execute(statement)
                self._conn.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) "
                    "VALUES (?, ?, ?)",
                    (migration.version, migration.name, utc_now()),
                )

    # -- magazines ---------------------------------------------------------

    def create_magazine(
        self,
        name: str,
        slug: str,
        directory: str | Path,
        language: str = DEFAULT_LANGUAGE,
    ) -> Magazine:
        created_at = utc_now()
        language = normalize_language(language)
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO magazines("
                "name, slug, directory, created_at, language"
                ") VALUES (?, ?, ?, ?, ?)",
                (name, slug, str(directory), created_at, language),
            )
        logger.debug(
            "SQL: created magazine %r (slug=%s, id=%d, language=%s)",
            name,
            slug,
            int(cursor.lastrowid),
            language,
        )
        return Magazine(
            id=int(cursor.lastrowid),
            name=name,
            slug=slug,
            directory=Path(directory),
            created_at=created_at,
            language=language,
        )

    def get_magazine(self, magazine_id: int) -> Magazine | None:
        row = self._conn.execute(
            "SELECT * FROM magazines WHERE id = ?", (magazine_id,)
        ).fetchone()
        return self._row_to_magazine(row) if row else None

    def find_magazine(self, name: str) -> Magazine | None:
        row = self._conn.execute(
            "SELECT * FROM magazines WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        return self._row_to_magazine(row) if row else None

    def list_magazines(self) -> list[Magazine]:
        rows = self._conn.execute(
            "SELECT * FROM magazines ORDER BY name COLLATE NOCASE"
        ).fetchall()
        logger.debug("SQL: list magazines -> %d row(s)", len(rows))
        return [self._row_to_magazine(row) for row in rows]

    def slug_exists(self, slug: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM magazines WHERE slug = ?", (slug,)
        ).fetchone()
        return row is not None

    def delete_magazine(self, magazine_id: int) -> None:
        logger.debug("SQL: delete magazine id=%d", magazine_id)
        with self._conn:
            self._conn.execute("DELETE FROM magazines WHERE id = ?", (magazine_id,))

    def count_issues(self, magazine_id: int) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS count FROM issues WHERE magazine_id = ?",
            (magazine_id,),
        ).fetchone()
        return int(row["count"])

    # -- issues ------------------------------------------------------------

    def next_issue_number(self, magazine_id: int) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(number), 0) + 1 AS next FROM issues "
            "WHERE magazine_id = ?",
            (magazine_id,),
        ).fetchone()
        return int(row["next"])

    def create_issue(
        self,
        magazine_id: int,
        number: int,
        directory: str | Path,
        sources: Sequence[ArticleSource],
    ) -> Issue:
        if number < 1:
            raise ValueError("Issue number must be positive.")
        if not sources:
            raise ValueError("An issue needs at least one article.")
        created_at = utc_now()
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO issues(magazine_id, number, directory, created_at) "
                "VALUES (?, ?, ?, ?)",
                (magazine_id, number, str(directory), created_at),
            )
            issue_id = int(cursor.lastrowid)
            for position, source in enumerate(sources, start=1):
                self._conn.execute(
                    "INSERT INTO articles("
                    "issue_id, position, input_keywords, input_urls"
                    ") VALUES (?, ?, ?, ?)",
                    (
                        issue_id,
                        position,
                        json.dumps(list(source.keywords), ensure_ascii=False),
                        json.dumps(list(source.urls), ensure_ascii=False),
                    ),
                )
        logger.debug(
            "SQL: created issue #%d (id=%d, magazine_id=%d, %d article(s))",
            number,
            issue_id,
            magazine_id,
            len(sources),
        )
        return Issue(
            id=issue_id,
            magazine_id=magazine_id,
            number=number,
            directory=Path(directory),
            title=None,
            status="draft",
            created_at=created_at,
            generated_at=None,
        )

    def get_issue(self, issue_id: int) -> Issue | None:
        row = self._conn.execute(
            "SELECT * FROM issues WHERE id = ?", (issue_id,)
        ).fetchone()
        return self._row_to_issue(row) if row else None

    def get_issue_by_number(
        self, magazine_id: int, number: int
    ) -> Issue | None:
        row = self._conn.execute(
            "SELECT * FROM issues WHERE magazine_id = ? AND number = ?",
            (magazine_id, number),
        ).fetchone()
        return self._row_to_issue(row) if row else None

    def list_issues(self, magazine_id: int) -> list[Issue]:
        rows = self._conn.execute(
            "SELECT * FROM issues WHERE magazine_id = ? ORDER BY number",
            (magazine_id,),
        ).fetchall()
        logger.debug(
            "SQL: list issues for magazine_id=%d -> %d row(s)",
            magazine_id,
            len(rows),
        )
        return [self._row_to_issue(row) for row in rows]

    def set_issue_status(
        self,
        issue_id: int,
        status: str,
        generated_at: str | None = None,
    ) -> None:
        if status not in {"draft", "generating", "generated", "failed"}:
            raise ValueError(f"Unknown issue status: {status}")
        if status == "generated" and generated_at is None:
            generated_at = utc_now()
        if status != "generated":
            if status == "generating":
                generated_at = None
        logger.debug(
            "SQL: set issue id=%d status=%s", issue_id, status
        )
        with self._conn:
            self._conn.execute(
                "UPDATE issues SET status = ?, generated_at = ? WHERE id = ?",
                (status, generated_at, issue_id),
            )

    def save_plan(
        self,
        issue_id: int,
        title: str,
        articles: Iterable[ArticlePlanUpdate],
    ) -> None:
        articles = tuple(articles)
        logger.debug(
            "SQL: save plan for issue id=%d (%d article(s), title=%r)",
            issue_id,
            len(articles),
            title,
        )
        with self._conn:
            self._conn.execute(
                "UPDATE issues SET title = ? WHERE id = ?", (title, issue_id)
            )
            for update in articles:
                self._conn.execute(
                    "UPDATE articles SET topic = ?, keywords = ?, "
                    "author_name = ?, format_name = ?, prompt = ? "
                    "WHERE issue_id = ? AND position = ?",
                    (
                        update.topic,
                        json.dumps(list(update.keywords), ensure_ascii=False),
                        update.author_name,
                        update.format_name,
                        update.prompt,
                        issue_id,
                        update.position,
                    ),
                )

    def delete_issue(self, issue_id: int) -> None:
        logger.debug("SQL: delete issue id=%d", issue_id)
        with self._conn:
            self._conn.execute("DELETE FROM issues WHERE id = ?", (issue_id,))

    # -- articles ----------------------------------------------------------

    def list_articles(self, issue_id: int) -> list[Article]:
        rows = self._conn.execute(
            "SELECT * FROM articles WHERE issue_id = ? ORDER BY position",
            (issue_id,),
        ).fetchall()
        logger.debug(
            "SQL: list articles for issue_id=%d -> %d row(s)",
            issue_id,
            len(rows),
        )
        return [self._row_to_article(row) for row in rows]

    # -- format settings ---------------------------------------------------

    def disable_format(self, name: str) -> None:
        logger.debug("SQL: disable format %r", name)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO disabled_formats(name, disabled_at)
                VALUES (?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    disabled_at = excluded.disabled_at
                """,
                (name, utc_now()),
            )

    def enable_format(self, name: str) -> None:
        logger.debug("SQL: enable format %r", name)
        with self._conn:
            self._conn.execute(
                "DELETE FROM disabled_formats "
                "WHERE name = ? COLLATE NOCASE",
                (name,),
            )

    def is_format_disabled(self, name: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM disabled_formats "
            "WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()
        return row is not None

    def disabled_format_names(self) -> set[str]:
        rows = self._conn.execute(
            "SELECT name FROM disabled_formats ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return {str(row["name"]) for row in rows}

    def list_disabled_formats(self) -> dict[str, str]:
        rows = self._conn.execute(
            "SELECT name, disabled_at FROM disabled_formats "
            "ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return {
            str(row["name"]): str(row["disabled_at"]) for row in rows
        }

    # -- author profiles ---------------------------------------------------

    def list_author_profiles(self) -> list[AuthorProfile]:
        rows = self._conn.execute(
            "SELECT * FROM author_profiles ORDER BY author_key"
        ).fetchall()
        logger.debug("SQL: list author profiles -> %d row(s)", len(rows))
        return [self._row_to_author_profile(row) for row in rows]

    def get_author_profile(self, author_key: str) -> AuthorProfile | None:
        row = self._conn.execute(
            "SELECT * FROM author_profiles WHERE author_key = ?",
            (author_key,),
        ).fetchone()
        return self._row_to_author_profile(row) if row else None

    def upsert_author_profile(self, profile: AuthorProfile) -> None:
        logger.debug(
            "SQL: upsert author profile %r (display_name=%r)",
            profile.author_key,
            profile.display_name,
        )
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO author_profiles(
                    author_key, display_name, blurb, prompt_hash, model,
                    created_at, sex, portrait
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(author_key) DO UPDATE SET
                    display_name = excluded.display_name,
                    blurb = excluded.blurb,
                    prompt_hash = excluded.prompt_hash,
                    model = excluded.model,
                    created_at = excluded.created_at,
                    sex = excluded.sex,
                    portrait = excluded.portrait
                """,
                (
                    profile.author_key,
                    profile.display_name,
                    profile.blurb,
                    profile.prompt_hash,
                    profile.model,
                    profile.created_at,
                    profile.sex,
                    profile.portrait,
                ),
            )

    # -- article metadata --------------------------------------------------

    def save_article_metadata(
        self, article_id: int, metadata: ArticleMetadata
    ) -> None:
        logger.debug(
            "SQL: save article metadata for article_id=%d", article_id
        )
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO article_metadata(
                    article_id, title, subtitle, lead,
                    author_display_name, author_blurb, author_portrait,
                    generated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(article_id) DO UPDATE SET
                    title = excluded.title,
                    subtitle = excluded.subtitle,
                    lead = excluded.lead,
                    author_display_name = excluded.author_display_name,
                    author_blurb = excluded.author_blurb,
                    author_portrait = excluded.author_portrait,
                    generated_at = excluded.generated_at
                """,
                (
                    article_id,
                    metadata.title,
                    metadata.subtitle,
                    metadata.lead,
                    metadata.author_display_name,
                    metadata.author_blurb,
                    metadata.author_portrait,
                    utc_now(),
                ),
            )

    def get_article_metadata(
        self, article_id: int
    ) -> ArticleMetadata | None:
        row = self._conn.execute(
            "SELECT * FROM article_metadata WHERE article_id = ?",
            (article_id,),
        ).fetchone()
        if row is None:
            return None
        return ArticleMetadata(
            title=str(row["title"] or ""),
            subtitle=str(row["subtitle"] or ""),
            lead=str(row["lead"] or ""),
            author_display_name=str(row["author_display_name"] or ""),
            author_blurb=str(row["author_blurb"] or ""),
            author_portrait=str(row["author_portrait"] or ""),
        )

    # -- row mapping -------------------------------------------------------

    @staticmethod
    def _row_to_magazine(row: sqlite3.Row) -> Magazine:
        return Magazine(
            id=int(row["id"]),
            name=str(row["name"]),
            slug=str(row["slug"]),
            directory=Path(row["directory"]),
            created_at=str(row["created_at"]),
            language=normalize_language(
                str(row["language"] or DEFAULT_LANGUAGE)
            ),
        )

    @staticmethod
    def _row_to_issue(row: sqlite3.Row) -> Issue:
        return Issue(
            id=int(row["id"]),
            magazine_id=int(row["magazine_id"]),
            number=int(row["number"]),
            directory=Path(row["directory"]),
            title=row["title"],
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            generated_at=row["generated_at"],
        )

    @staticmethod
    def _row_to_article(row: sqlite3.Row) -> Article:
        return Article(
            id=int(row["id"]),
            issue_id=int(row["issue_id"]),
            position=int(row["position"]),
            input_keywords=_loads_list(row["input_keywords"]),
            input_urls=_loads_list(row["input_urls"]),
            topic=str(row["topic"] or ""),
            keywords=_loads_list(row["keywords"]),
            author_name=row["author_name"],
            format_name=row["format_name"],
            prompt=str(row["prompt"] or ""),
        )

    @staticmethod
    def _row_to_author_profile(row: sqlite3.Row) -> AuthorProfile:
        return AuthorProfile(
            author_key=str(row["author_key"]),
            display_name=str(row["display_name"]),
            blurb=str(row["blurb"]),
            prompt_hash=str(row["prompt_hash"]),
            model=str(row["model"]),
            created_at=str(row["created_at"]),
            sex=str(row["sex"] or ""),
            portrait=str(row["portrait"] or ""),
        )


