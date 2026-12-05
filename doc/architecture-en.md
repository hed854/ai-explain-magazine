# Architecture Overview 🇬🇧

[🇫🇷 Version française](architecture-fr.md)

AEM Prototype 1 is a local-first Markdown magazine generator. A small
PydanticAI pipeline writes a complete issue from user-supplied sources, using
an OpenAI-compatible local server (LM Studio by default).

## Pipeline at a glance

```mermaid
flowchart TD
    Sources["User sources<br/>keywords and/or URLs"] --> Mapper["Mapper<br/>(deterministic, NotAgent)"]
    Mapper --> A1["Article 1<br/>Research → Write → Metadata"]
    Mapper --> A2["Article 2<br/>Research → Write → Metadata"]
    Mapper --> AN["Article N<br/>Research → Write → Metadata"]
    A1 --> Reducer["Reducer<br/>(deterministic, NotAgent)"]
    A2 --> Reducer
    AN --> Reducer
    Reducer --> Markdown["issue-NNN.md"]
    Markdown --> HTML["generate html<br/>(deterministic, no LLM)"]
    HTML --> Output["issue-NNN.html + assets/"]
```

The pipeline is deliberately linear:

```text
mapper -> article 1 steps -> ... -> article N steps -> reducer
```

Writers are never run in parallel. Each model call must finish before the next
one starts, which keeps the memory footprint suitable for an 8 GB VRAM machine.

## Stages

### 1. Mapper — deterministic (`MapperNotAgent`)

- Reads the issue's articles, the author catalog and the format catalog.
- Topic = first user keyword (or the URL host when only URLs were supplied).
- Keywords = all user keywords (or URL hosts).
- Draws author voices **with replacement** (the same voice can sign two
  articles).
- Draws formats **without replacement**.
- Fails with a clear `MapperError` when the issue has more articles than
  available formats.
- Produces a `MagazinePlan` containing the issue title and the planned
  articles.

### 2. Per-article step chain

Each step receives and returns an `ArticleContext` (`task`, `research`,
`draft`, `metadata`, `issue_directory`). The default chain is:

- **`ResearchStep`** — for each URL source, fetches the page
  deterministically, then asks Granite for one summary per URL. Successful
  summaries are written to `research-NN.md` and appended to the writer prompt.
  Articles without URLs skip this step. A research failure is recorded but
  never fails the issue.
- **`WriteStep`** — routes the `interview` format to the **Interviewer Agent**
  (IBM Granite) and every other format to the **Writer Agent** (Gemma 12B QAT).
  Routing goes through `ArticleRoute`; exactly one fallback route
  (`formats=None`) is required.
- **`MetadataStep`** — runs the **Metadata Agent** (Granite 4 tiny by default)
  after the draft. It extracts the title and lead deterministically, generates
  the subtitle and the **per-article author blurb**, and assigns a **stable
  fake byline** generated once per author voice and persisted. The name's
  implied sex selects the matching portrait.

### 3. Reducer — deterministic (`concatenate_articles`)

- Writes an H1 with the magazine name and issue number.
- Renders each article with its portrait, `*By {display_name}*` and its blurb.
- For interviews, replaces the line-leading `**Journalist:**` marker with
  `**{display_name}:**` (fenced code is untouched).
- Does not render the subtitle or the copied lead: the article already
  contains its opening paragraph, and those fields are reserved for a future
  table of contents.
- Writes the final Markdown atomically to `issue-NNN.md`.

## Agent contract

Every pipeline stage implements the same minimal interface:

```python
await agent.run(request) -> AgentResult[output]
```

- `NotAgent` wraps a pure sync function for deterministic stages (mapper,
  reducer).
- `PydanticAgent` adapts a PydanticAI agent. It logs the prompt at INFO and
  the model output at DEBUG, strips one outer Markdown code fence, and
  supports an `empty_error`.
- `ResearchAgent` orchestrates deterministic fetching and one model call per
  URL.
- The metadata agent uses PydanticAI `NativeOutput` + output validators (not
  function tools) and `retries=2`.

## Design constraints

- **The pipeline is linear and sequential.** Writers are never run in
  parallel; each model call must finish before the next starts.
- **`spec.md` is the original brief, not always the current truth.** In the
  implementation, the mapper and the reducer are deterministic `NotAgent`s.
- **Generated Markdown is never stored in SQLite.** Only magazine, issue,
  article, source, plan and prompt metadata live in the database.
- **The HTML edition is a deterministic post-generation step.** It is not an
  agent and never calls an LLM.
- **Unsplash photos are hotlinked, never re-hosted.**
- **The magazine editorial prompt belongs to the user.** The CLI creates a
  blank `magazine.md` but never edits it.

## Model roles

| Variable | Default | Role |
| --- | --- | --- |
| `AEM_BASE_URL` | `http://localhost:1234/v1` | OpenAI-compatible endpoint (LM Studio). |
| `AEM_WRITER_MODEL` | `google/gemma-3-12b` | Regular article formats. |
| `AEM_INTERVIEWER_MODEL` | `ibm/granite-3.3-8b-instruct` | `interview` format. |
| `AEM_RESEARCH_MODEL` | `AEM_INTERVIEWER_MODEL` | One summary per URL source. |
| `AEM_METADATA_MODEL` | `ibm/granite-4-h-tiny` | Byline, subtitle, blurb. |

The full configuration reference lives in
[technical-reference-en.md](technical-reference-en.md).

## Module map

| Path | Responsibility |
| --- | --- |
| `aem/__main__.py` | `python -m aem` entry point. |
| `aem/cli.py` | argparse + Rich CLI, command handlers, pipeline wiring. |
| `aem/config.py` | `Settings.from_env()`, path defaults, base URL normalization. |
| `aem/models.py` | Frozen dataclasses and request/result models. |
| `aem/schemas.py` | Pydantic models for structured outputs. |
| `aem/agents.py` | Agent protocol, `NotAgent`, PydanticAI adapters, mapper, research, writer, interviewer, metadata, reducer helpers. |
| `aem/pipeline.py` | `MagazinePipeline`, per-article `ArticleStep` chain, `ArticleRoute`, dry-run, status transitions. |
| `aem/prompts.py` | Article/research prompt templates and writer/interviewer instructions. |
| `aem/research.py` | Deterministic per-URL fetching, truncation and research rendering. |
| `aem/metadata.py` | Deterministic title/lead extraction, validators, fallbacks, prompt hashing. |
| `aem/library.py` | Load author/format prompts from directories. |
| `aem/db.py` | SQLite wrapper and append-only migrations. |
| `aem/storage.py` | Slug helpers, safe tree deletion, atomic writes. |
| `aem/logging_setup.py` | Rich console + per-issue file logging. |
| `aem/self_check.py` | Configuration, storage, LM Studio, catalogs, database, templates and Unsplash checks. |
| `aem/unsplash.py` | Unsplash search, cache, photo picker, download trigger, attribution. |
| `aem/html_magazine.py` | Markdown parsing, assets/credits, HTML rendering and publication. |
| `aem/templates/` | Inline magazine CSS and flipbook/pagination JavaScript. |
| `tests/` | `unittest` suites using fake agents; no network. |
