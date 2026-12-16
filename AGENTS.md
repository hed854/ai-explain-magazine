# AGENTS.md — AEM Prototype 1

Practical orientation for coding agents working in this repository. Read this
before changing the pipeline, storage, prompts or CLI.

## What this project is

AEM Prototype 1 is a **local-first Markdown magazine generator**. A small
pipeline writes a magazine issue from user-supplied sources, using an
OpenAI-compatible local server (LM Studio by default), PydanticAI and a Rich
CLI.

Flow:

```text
mapper (deterministic)
  -> article 1 step chain (research, writer/interviewer, then metadata)
  -> article 2 step chain
  -> ...
  -> reducer (deterministic)
  -> data/library/<magazine-slug>/<NNN>/issue-xxx.md
  -> `generate html` -> issue.html + assets/
```

Everything is stored on the local filesystem / SQLite. The app itself needs no
internet access, except for the optional Unsplash photo search used by
`generate html`; without it, the HTML edition uses local overrides or
placeholders.

## Non-negotiable constraints

- **The pipeline is linear and sequential.** Never run article writers in
  parallel. The target machine has ~8 GB VRAM; each model call must finish
  before the next starts.
- **`spec.md` is the original brief, not always the current truth.** In the
  implementation, the mapper and reducer are deterministic `NotAgent`s, not
  LLM agents. Do not "restore" Granite mapper/reducer calls without an explicit
  request.
- **Generated Markdown is never stored in SQLite.** Only magazine/issue/article
  metadata, sources, plans and prompts live in the database. The HTML edition
  and image credits are filesystem artifacts too.
- **The HTML edition is a deterministic post-generation step.** It is not an
  agent and never calls an LLM. It parses the assembled Markdown and combines
  it with `article_metadata`.
- **Unsplash photos are hotlinked, never re-hosted.** Follow the Unsplash API
  guidelines: use the returned `photo.urls` URLs, trigger the photo's download
  endpoint, credit the photographer and Unsplash with UTM links, and keep the
  Access Key/Secret Key confidential. Local overrides in `assets/` are allowed.
- **The magazine editorial prompt is owned by the user.** The CLI creates a
  blank `magazine.md` but never edits it.
- **Language belongs to the magazine.** Each magazine is created as English
  (default) or French, and every issue uses that language. Research stays in
  English; the writer and metadata agent are instructed to produce the target
  language. Language is immutable after creation.
- **Upstream compatibility matters.** Keep `python -m aem ...` working and keep
  the public CLI shape documented in `README.md`.

## Quick start

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then match model IDs to LM Studio

python -m aem self-check
python -m aem new magazine
python -m aem new issue
python -m aem generate issue --dry-run
python -m aem generate issue
python -m aem generate html
```

Run the test suite (no LM Studio required — tests use fake agents):

```bash
python -m unittest discover -s tests -v
```

## CLI commands

| Command | Purpose |
| --- | --- |
| `python -m aem self-check [--timeout N]` | Check `.env`, endpoint, models, catalogs, DB; non-zero on errors. |
| `python -m aem new magazine [--language en\|fr]` | Prompt for a name and language; create DB row, directory and blank `magazine.md`. |
| `python -m aem new issue` | Choose magazine, article count, sources (keywords and/or URLs). |
| `python -m aem list magazines` | Name, language, prompt file and editorial prompt. |
| `python -m aem list issues` | Issue number, status, directory, sources, authors, formats. |
| `python -m aem list authors [--language en\|fr]` | Author prompt catalog, including language overrides. |
| `python -m aem list formats [--language en\|fr]` | Format prompt catalog with enabled/disabled status and language overrides. |
| `python -m aem disable format` | Temporarily exclude a format from mapper draws for all magazines. |
| `python -m aem enable format` | Re-enable a disabled format. |
| `python -m aem delete issue` | Confirm, then delete DB rows + directory. |
| `python -m aem delete magazine` | Big warning; delete magazine, its issues and whole directory. |
| `python -m aem generate issue` | Run the full pipeline. |
| `python -m aem generate issue --dry-run` | Run only the mapper and print consolidated prompts; writes nothing. |
| `python -m aem generate issue --skip-check` | Skip the LM Studio reachability preflight. |
| `python -m aem generate html` | Build `issue.html` from an existing issue; no LLM calls. |
| `python -m aem generate html --no-images` | Skip Unsplash; use local overrides or placeholders. |
| `python -m aem generate html --refresh-images` | Search Unsplash again instead of reusing credits. |
| `python -m aem generate html --cover-query "..."` | Override the automatic cover search. |

`--dry-run` needs no LM Studio. Full generation preflights the endpoint unless
`--skip-check` is passed.

## Architecture / module map

| Path | Responsibility |
| --- | --- |
| `aem/__main__.py` | `python -m aem` entry point; calls `cli.main()`. |
| `aem/cli.py` | argparse + Rich CLI, command handlers, wiring of `PipelineSteps`. |
| `aem/config.py` | `Settings.from_env()`, path defaults, base URL normalization, log level. |
| `aem/models.py` | Frozen dataclasses: `Magazine`, `Issue`, `Article`, `ArticleTask`, requests, results. |
| `aem/schemas.py` | Pydantic models used as structured outputs (`MagazinePlan`, `AuthorProfileOut`, `ArticleMetadataOut`). |
| `aem/agents.py` | `Agent` protocol, `NotAgent`, PydanticAI adapters, mapper, research, writer, interviewer, metadata agent, reducer. |
| `aem/pipeline.py` | `MagazinePipeline`, per-article `ArticleStep` chain, `ArticleRoute`, dry-run, status transitions. |
| `aem/language.py` | Supported magazine languages, normalization and localization helpers. |
| `aem/prompts.py` | Article/research prompt templates and writer/interviewer/profile/subtitle instructions. |
| `aem/research.py` | Deterministic per-URL fetching, truncation and research Markdown rendering. |
| `aem/metadata.py` | Deterministic title/lead extraction, validators, fallbacks, prompt hashing. |
| `aem/library.py` | Load author/format prompts from directories. |
| `aem/db.py` | SQLite wrapper and append-only migrations. |
| `aem/storage.py` | Slug helpers, safe tree deletion, atomic text/binary/copy writes. |
| `aem/logging_setup.py` | Rich console + per-issue file logging. |
| `aem/self_check.py` | Configuration, storage, LM Studio, catalogs, database, HTML templates and Unsplash checks. |
| `aem/unsplash.py` | Unsplash search, 24 h response cache, photo picker, download trigger, attribution URLs. |
| `aem/html_magazine.py` | Parses assembled Markdown, prepares assets/credits, renders and publishes `index.html`. |
| `aem/templates/issue.css`, `aem/templates/issue.js`, `aem/templates/mermaid.min.js` | Inline magazine styling, flipbook/pagination runtime and vendored Mermaid diagrams. |
| `tests/` | `unittest` suites using fake agents; no network. |
| `capture_server.py`, `debug/` | Local debugging tools for capturing/replaying LM Studio requests. Not runtime code. |

## Pipeline details

### 1. Mapper — `MapperNotAgent` (deterministic)

- Reads the issue's articles, author catalog and format catalog.
- Topic = first user keyword (or URL host when only URLs were supplied).
- Keywords = all user keywords (or URL hosts).
- Authors are sampled **with replacement** (the same voice can appear twice).
- Formats are sampled **without replacement**.
- If article count > format count, generation fails with a clear `MapperError`.
- Produces `MagazinePlan(title=..., articles=[PlannedArticle, ...])`.
- The issue title is `"{magazine name} - Issue #{n}"` in English and
  `"{magazine name} - Numéro {n}"` in French.

The pipeline validates that the mapper returned exactly one plan per article
position and that the chosen author/format names exist.

### 2. Per-article step chain

`PipelineSteps.article_steps` is an ordered tuple. Each step receives and
returns an `ArticleContext` (`task`, `research`, `draft`, `metadata`,
`issue_directory`), so steps can be inserted, removed or reordered.

Default chain (composed in `aem/cli.py`):

- `ResearchStep` — for articles with URL sources, fetches each URL
  deterministically, asks Granite for one summary per URL, writes
  `research-xx.md` in the issue directory and appends the successful
  summaries to the writer prompt. Articles without URLs skip research.
- `WriteStep` — routes `interview` format to `PydanticInterviewer` (IBM
  Granite) and every other format to `PydanticWriter` (Gemma 4 QAT).
  Routing is via `ArticleRoute`; exactly one fallback route
  (`formats=None`) is required.
- `MetadataStep` — runs `MetadataAgent` after the draft.

`ResearchStep` must stay before `WriteStep`. It is deterministic around the
model: Python chooses the URLs, fetch order, truncation, headings and file
name; Granite only summarizes one source at a time. Research failures are
warnings and must not fail an issue.

At the end of each chain the draft must be non-empty, and metadata is saved to
`article_metadata`.

### 3. Reducer — `concatenate_articles` via `NotAgent` (deterministic)

- Writes an H1 with the magazine name and issue number.
- Renders each article, inserting the author portrait, `*By {display_name}*`
  and the per-article author blurb after the article's first heading.
- For `interview` articles, replaces the line-leading `**Journalist:**`
  placeholder with `**{display_name}:**`; fenced code is untouched.
- Normalizes fenced code blocks: backtick fences glued to surrounding text or
  to a following heading are split onto standalone lines so the block is
  parsed and rendered correctly.
- The portrait link is relative to the issue Markdown file.
- Does **not** render the subtitle or the copied lead (the article already
  contains its opening paragraph; those fields are for a future TOC).
- Writes the final Markdown atomically to `issue-xxx.md`.

### Status transitions

`draft` -> `generating` -> `generated` (with `generated_at`) or `failed` on any
exception. Regenerating an already-generated issue asks for confirmation.

### HTML publisher (`generate html`, deterministic)

`aem.html_magazine.publish_issue_html` is not part of `MagazinePipeline` and is
not an agent. It reads `issue-xxx.md`, loads the article rows and
`article_metadata`, splits the Markdown at the known article titles, strips the
reducer's portrait/byline/blurb block, and renders the HTML edition. Inline
`$...$` and block `$$...$$` LaTeX are converted to MathML with
`latex2mathml`; fenced code blocks are highlighted with Pygments. `mermaid`
fences render to client-side SVG using the vendored `mermaid.min.js` runtime
(inlined only when an issue contains Mermaid; strict security mode; fallback to
the source code block on error). Diagrams render before pagination and are
never split across pages. It writes
`index.html`, copies author portraits into `assets/portraits/`, and writes
`assets/credits.json`. Article image queries use two randomly selected
keywords plus the article topic; localized titles are not used. The cover
query uses two random keywords per article. Unsplash images are hotlinked
with attribution and are never copied. Publication failures raise `HtmlPublishError` and do not change
the issue status. The interface also exposes a Save as PDF action: the print
edition clones each paginated page into one A4 sheet, scaled to fit without
re-paginating.

## Data & storage

Default layout (all paths overridable via env vars):

```text
data/
├── aem.db                         # SQLite: magazines, issues, articles, plans, profiles, metadata
├── authors/<name>.md              # filename stem = author name, content = voice prompt
├── authors/<lang>/<name>.md       # optional language override (e.g. fr/)
├── formats/<name>.md              # filename stem = format name, content = format prompt
├── formats/<lang>/<name>.md       # optional language override (e.g. fr/)
└── library/<magazine-slug>/
    ├── magazine.md                # editorial prompt, read fresh at each generation
    └── <NNN>/
        ├── issue-xxx.md           # final Markdown (not in DB)
        ├── index.html             # HTML5 edition (after generate html)
        ├── research-xx.md         # per-article URL summaries (if URLs supplied)
        ├── assets/
        │   ├── credits.json       # Unsplash/local image credits
        │   ├── portraits/         # copied author portraits
        │   └── cover.*, article-NN.*  # optional local overrides
        └── generation.log         # recreated at the start of each generation
```

- The HTML publisher parses `issue-xxx.md` and reads `article_metadata`; it
  never regenerates content. It writes `index.html` and `assets/credits.json`
  atomically. Unsplash photos are hotlinked, not stored.
- HTML publication is a separate command. `generate issue` must not publish it
  implicitly.

- Prompt catalogs: non-empty text files only; suffixes `""`, `.md`,
  `.markdown`, `.txt`, `.prompt`. Images (e.g. author portraits `*.png`) are
  ignored. Adding/removing files changes the catalog; no DB change needed.
- Language overrides live in `data/authors/<lang>/` and
  `data/formats/<lang>/`. They use the same filename stems as the base catalog
  and are merged on top of it; missing translations fall back to the base
  prompt. English (`en`) uses the base catalog directly.
- SQLite migrations are **append-only**: add a new `Migration` entry to
  `MIGRATIONS` in `aem/db.py`; never edit an applied migration.
- Tables: `magazines`, `issues`, `articles`, `schema_migrations`,
  `author_profiles`, `article_metadata`.
- Deletion always goes through `storage.remove_tree`, which refuses paths
  outside the library root. Keep that guard.
- Final writes use `write_text_atomic` (temp file + `os.replace`); binary and
  copy helpers are `write_bytes_atomic` and `copy_file_atomic`.

## Configuration (`.env`)

`Settings.from_env()` uses `find_dotenv(usecwd=True)` and loads `.env` from the
working directory or a parent.

| Variable | Default | Notes |
| --- | --- | --- |
| `AEM_BASE_URL` | `http://localhost:1234/v1` | Missing scheme -> `http://`; missing path -> `/v1`. |
| `AEM_API_KEY` | `lm-studio` | Sent as bearer token. |
| `AEM_INTERVIEWER_MODEL` | `ibm/granite-3.3-8b-instruct` | Used for `interview` format. |
| `AEM_WRITER_MODEL` | `google/gemma-3-12b` | Used for all other formats. |
| `AEM_METADATA_MODEL` | `ibm/granite-4-h-tiny` | Bylines, subtitles, blurbs. |
| `AEM_RESEARCH_MODEL` | `AEM_INTERVIEWER_MODEL` | One summary per URL source. |
| `AEM_RESEARCH_TIMEOUT` | `30` | Per-URL fetch timeout in seconds. |
| `AEM_RESEARCH_MAX_CHARS` | `20000` | Max page characters sent to the research model. |
| `AEM_RESEARCH_TEMPERATURE` | `0.0` | Sampling temperature for summaries. |
| `AEM_RESEARCH_ALLOW_LOCAL_URLS` | `false` | Allow private/local URLs; keep false normally. |
| `AEM_TEMPERATURE` | model default | Optional. |
| `AEM_GENERATION_TIMEOUT` | `1800` | Per-attempt deadline; raise on slow hardware. |
| `AEM_GENERATION_RETRIES` | `0` | Keep 0: retrying a timeout restarts the article. |
| `AEM_CHECK_TIMEOUT` | `5` | Self-check/preflight timeout. |
| `AEM_LOG_LEVEL` | `INFO` | `ERROR`, `WARNING`, `INFO`, `DEBUG`. |
| `AEM_UNSPLASH_ACCESS_KEY` | empty | Optional. Public photo search key; never commit it. |
| `AEM_UNSPLASH_TIMEOUT` | `10` | Unsplash request timeout in seconds. |
| `AEM_UNSPLASH_CACHE_DIR` | `<data>/cache/unsplash` | 24 h search-response cache. |
| `AEM_DATA_DIR` | `data` | Base for other defaults. |
| `AEM_LIBRARY_DIR` | `<data>/library` | Magazine/issue trees. |
| `AEM_AUTHORS_DIR` | `<data>/authors` | Author prompts. |
| `AEM_FORMATS_DIR` | `<data>/formats` | Format prompts. |
| `AEM_DB_PATH` | `<data>/aem.db` | SQLite file. |

PydanticAI model settings forward `timeout` and `max_retries`. Without this, the
OpenAI SDK's 600 s default would silently cut off local generation.

## Agent contract and extension points

Every pipeline stage implements:

```python
await agent.run(request) -> AgentResult[output]
```

- `NotAgent` wraps a pure sync function for deterministic stages.
- `PydanticAgent` adapts a PydanticAI agent. It logs the prompt at INFO and the
  model output at DEBUG, strips one outer Markdown code fence, and supports an
  `empty_error`.
- `ResearchAgent` orchestrates deterministic fetching and one model call per
  URL; `PydanticResearchAgent` wires it to Granite and the PydanticAI
  `web-fetch` extra.
- The metadata agent uses PydanticAI `NativeOutput` + output validators (not
  function tools) and `retries=2`.

To add a per-article stage:

1. Add/choose a dataclass in `aem/models.py` if new input/output is needed.
2. Implement a step with `name`, `describe(context)` and
   `async run(context) -> ArticleContext` in `aem/pipeline.py`.
3. Insert it into `PipelineSteps.article_steps` in `aem/cli.py`.
4. Add tests using fake agents (see `tests/test_pipeline.py`).

Prompt construction must stay in `aem/prompts.py`
(`build_article_prompt` / `format_sources`); the consolidated prompt shape is:

```text
Write an article about {topic} ({keywords}).
You write as {author_prompt}.
Main sources (visit websites): {sources}
The article should follow this format: {format_prompt}
The article should also follow the editorial requirements: {magazine_prompt}
Write the finished article in {language}.
```

`language` is the magazine language. `ArticleTask`, `WriteRequest`,
`MetadataRequest`, `PlanRequest` and `AssemblyRequest` carry it so the writer,
interviewer, metadata agent and reducer can localize their output. URLs are
fetched by `ResearchStep` when present; keyword-only articles still forward
their sources as references. Research prompts and `research-NN.md` stay in
English.

## Metadata and bylines

`MetadataAgent` runs after each draft:

- `title` and `lead` are extracted **deterministically** from the draft. The
  lead is a copy; the draft keeps its opening paragraph.
- The **author byline** is a stable fake human name generated once per author
  voice and persisted in `author_profiles`. It is reused across issues. If the
  author prompt changes, the stored profile is kept and a warning is logged.
- The name's implied **sex** is inferred from the generated name, then stored
  with the profile. The matching portrait is `<author>-01.png` for male and
  `<author>-02.png` for female. Legacy profiles are backfilled on first use.
- `subtitle` and `author_blurb` are generated **per article**, validated
  (subtitle 5–12 words, no title overlap; blurb 25–50 words, third person,
  mentions the byline, references title/topic, no AI/persona mentions). The
  metadata prompt receives the magazine language; fallbacks and pronoun /
  forbidden-word validators have French variants. French author-prompt
  overrides may change the stored prompt hash; the existing byline is kept and
  the mismatch is logged at INFO instead of WARNING.
- Every field has a deterministic fallback. Metadata/enrichment failures are
  logged as warnings and **must never fail an issue**.

The reducer renders the portrait, byline and blurb; subtitle and lead remain
stored but unrendered. The portrait link is issue-relative.

## Logging

- `configure_logging` attaches a `RichHandler` and, for real generation, a file
  handler to the `aem` logger. `generation.log` is truncated/recreated at the
  start of each run.
- INFO: mapper plan, chosen author/format, active agent, writer/interviewer
  prompts, research URL/prompt sizes, step durations, high-level pipeline
  progress.
- DEBUG: full research prompts, model output, SQL operations, assembled
  magazine.
- WARNING: missing/unverifiable enrichment, stale author profiles.
- ERROR: exceptions.

When adding pipeline behavior, log a high-level INFO line plus durations where
useful; keep verbose payloads at DEBUG.

## Testing and conventions

- Framework: standard library `unittest`, discovered from `tests/`.
- Tests use fake/recording agents and must not require LM Studio or network.
- Cover migration/storage behavior, prompt consolidation, mapper draws and
  format exhaustion, routing, step ordering, research fetching/summarizing,
  metadata fallbacks, dry-run, status transitions, log filtering,
  Markdown-to-HTML parsing, escaping, image fallbacks, local overrides, and
  the Unsplash client.
- Run the full suite before finishing a change.
- Style: Python 3.11+, `from __future__ import annotations`, frozen dataclasses
  for domain models, type hints, small pure helpers. Follow the surrounding
  code; there is no formatter/linter config in the repo.
- Prefer dedicated helpers in `storage.py`, `library.py` and `metadata.py` over
  ad-hoc filesystem/parsing code.
- Keep the CLI human-facing errors in `CliError`; unexpected errors are caught
  by `main()` and rendered as a Rich panel.

## Gotchas

- Do not parallelize writers or metadata calls.
- Do not store generated Markdown or HTML in SQLite.
- Do not let the metadata step raise: fall back instead.
- Do not let the research step raise: record per-source errors and continue.
- Research composition is deterministic: Python chooses URLs, order, headings
  and filenames; Granite only summarizes one URL at a time.
- Unsplash images are hotlinked; never copy API images into `assets/`. Local
  overrides are files the user placed there.
- HTML publication never calls an LLM and must not change issue status.
- The HTML template files are package data; keep them under `aem/templates/`.
- Do not edit old migrations; append a new one.
- Empty prompt files are ignored; renaming a file changes the catalog name.
- The mapper draws formats without replacement, so an issue cannot exceed the
  number of enabled format files. `disabled_formats` is global across
  magazines; disabling a format never edits its prompt file.
- French interview output uses `Entretien avec ...` and `**Journaliste:**`;
  both the validator and the reducer accept the French markers as well as the
  English ones. Keep the placeholder replacement working for both.
- The HTML publisher localizes its own reading-interface labels from
  `magazine.language`; the reducer localizes the H1, byline (`By`/`Par`) and
  `Journalist`/`Journaliste` replacement. Research output stays English.
- HTML article format labels are display-only translations
  (`terminology` → Terminologie, `pros-cons` → Pour-Contre, `diy` → Tutorial,
  `deep-dive` → Zoom, `interview` → Entretien). Never change the stored
  `format_name`: it is the catalog key and drives interview routing.
- `--dry-run` must not write files or mutate the database.
- The final issue file is `issue-xxx.md` (3-digit zero padding).
- `spec.md` still mentions LLM mapper/reducer and a `{input.*}` prompt syntax;
  the implementation and `README.md` are authoritative.

## Docker

```bash
docker build -t aem-prototype .
docker run --rm -it \
  -v aem-data:/data \
  -e AEM_BASE_URL=http://host.docker.internal:1234/v1 \
  aem-prototype list magazines
```

The image runs `python -m aem`, bakes prompts at `/app/prompts/authors` and
`/app/prompts/formats`, and mounts a volume at `/data`. On Linux,
`host.docker.internal` may need
`--add-host=host.docker.internal:host-gateway`.

## Debug tooling (not runtime)

- `capture_server.py` — fake OpenAI-compatible server that records POST bodies
  to `lmstudio_posts.jsonl` and returns a canned article.
- `debug/capture_player.py` — replay a captured chat-completion request.
- `debug/*.log`, `debug/*.json`, `debug/*.jsonl` — captured fixtures. Safe to
  ignore when changing application behavior.
