# AEM Prototype 1

A local-first Markdown magazine generator. A magazine issue is written by a
small PydanticAI pipeline running against an OpenAI-compatible local server
(LM Studio by default):

1. **Mapper** is a deterministic `NotAgent`. It derives a topic and keywords
   from the supplied sources, draws author voices **with replacement**, and
   draws article formats **without replacement**. If an issue has more articles
   than available formats, generation fails with a clear error.
2. Each article then runs an ordered **step chain**. The default chain is
   `ResearchStep -> WriteStep -> MetadataStep`:
   - `ResearchStep` fetches each URL source with PydanticAI's local web-fetch
     helper, asks Granite for one summary per URL, and writes
     `research-NN.md` in the issue directory. The writer receives the
     successful summaries. Articles without URL sources skip this step.
   - `WriteStep` routes the `interview` format to the **Interviewer Agent**
     (IBM Granite) and every other format to the **Writer Agent**
     (Gemma 12B QAT).
   - `MetadataStep` runs the **Metadata Agent** (IBM Granite 4 tiny by
     default, see `AEM_METADATA_MODEL`) after the article is written. It
     extracts the article title, copies the lead (the article keeps its
     opening paragraph), generates the article subtitle — stored in the
     database but not rendered yet, it is meant for a future table of
     contents — generates a **per-article author blurb**, and assigns a
     **stable fake author byline**: a plausible human name generated once
     per author voice and persisted in the database so it never changes
     between issues. The name's implied sex selects the matching portrait
     (`<author>-01.png` for male, `<author>-02.png` for female). The blurb
     is article-specific and is not cached per author. The byline, subtitle
     and blurb use PydanticAI native JSON-schema structured output with
     output validators (no function tools).
3. **Reducer** is a deterministic `NotAgent`: it writes an H1 with the magazine
   name and issue number, then renders each article with its portrait, byline
   and author blurb. The portrait link is issue-relative. The extracted lead
   is stored for later use but not rendered again. No LLM is involved.

All agents implement the same minimal contract:
`await agent.run(request) -> AgentResult[output]`. This applies to
deterministic `NotAgent` instances and PydanticAI-backed agents alike.

The pipeline is deliberately linear:
`mapper -> article 1 steps -> ... -> article N steps -> reducer`. Writers are
never run in parallel. This keeps the memory footprint suitable for an 8 GB
VRAM machine.

## Requirements

- Python 3.11+ (tested with 3.13)
- LM Studio (or any OpenAI-compatible endpoint) serving:
  - an interviewer model such as IBM Granite,
  - a writer model such as Gemma 12B QAT,
  - a research model such as IBM Granite (defaults to the interviewer model).
- No internet access is required by the app itself, except for the optional
  research step (when an article has URL sources) and the optional Unsplash
  photo search used by the HTML edition. Without an Unsplash Access Key, the
  HTML edition still builds with local images or designed placeholders.

## Installation

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

Copy the environment template and adjust the model identifiers to the names
shown in LM Studio:

```bash
cp .env.example .env
```

```dotenv
AEM_BASE_URL=http://localhost:1234/v1
AEM_API_KEY=lm-studio
AEM_INTERVIEWER_MODEL=ibm/granite-3.3-8b-instruct
AEM_WRITER_MODEL=google/gemma-3-12b
AEM_METADATA_MODEL=ibm/granite-4-h-tiny
AEM_RESEARCH_MODEL=ibm/granite-3.3-8b-instruct
AEM_GENERATION_TIMEOUT=1800
AEM_GENERATION_RETRIES=0
AEM_LOG_LEVEL=INFO
```

Run the CLI with `python -m aem ...`.

## Quick start

```bash
# 0. Verify .env, LM Studio, prompt catalogs and the database.
python -m aem self-check

# 1. Create a magazine. Choose a name, e.g. "AI Explain Magazine".
python -m aem new magazine

# 2. Put the editorial line in the generated prompt file, e.g. "tech magazine":
#    data/library/ai-explain-magazine/magazine.md

# 3. Create an issue and supply sources for each article.
python -m aem new issue

# 4. Inspect the consolidated article prompts without generating anything.
python -m aem generate issue --dry-run

# 5. Run the full pipeline.
python -m aem generate issue

# 6. Publish the HTML5 edition next to the Markdown (no model calls).
python -m aem generate html
```

The final issue is written to:

```
data/library/<magazine-slug>/<issue-number>/
├── issue-001.md      # final Markdown magazine
├── issue-001.html    # HTML5 edition (after generate html)
├── research-01.md    # URL summaries for article 1 (if URLs were supplied)
├── research-02.md    # URL summaries for article 2 (if URLs were supplied)
├── assets/           # portraits, credits, optional local images
└── generation.log    # generation log (recreated on each run)
```

## Commands

| Command | Description |
| --- | --- |
| `python -m aem new magazine` | Ask for a name, create the magazine directory and a blank `magazine.md`. |
| `python -m aem new issue` | Choose a magazine then the number of articles. For each article, enter keywords and/or URLs. At least one list must be filled. |
| `python -m aem list magazines` | Show each magazine, its prompt file and its editorial prompt. |
| `python -m aem list issues` | Show issue number, status, working directory, sources, chosen authors and formats. |
| `python -m aem list authors` | Show the author prompt catalog. |
| `python -m aem list formats` | Show the article format prompt catalog, including enabled/disabled status. |
| `python -m aem disable format` | Temporarily disable a format for all magazines; the mapper will not draw it. |
| `python -m aem enable format` | Re-enable a disabled format. |
| `python -m aem delete issue` | Delete an issue's database rows and working directory, after a warning. |
| `python -m aem delete magazine` | Delete a magazine, all its issues from the database and the whole directory, after a big warning. |
| `python -m aem generate issue` | Run the mapper, each article's step chain sequentially (research, writing, metadata), then the reducer. |
| `python -m aem generate html` | Build `issue-NNN.html` and `assets/` from an existing Markdown issue; no model calls. |
| `python -m aem generate issue --dry-run` | Run only the mapper and print the consolidated article prompts. Writes no file and changes nothing in the database. |
| `python -m aem self-check` | Read `.env`, query the LM Studio `/models` endpoint, verify the configured models, prompt catalogs and database. Exits non-zero on errors. |

`--dry-run` only runs the deterministic mapper, so it does not need LM Studio.
Full generation runs the LM Studio reachability check first; use
`--skip-check` to bypass it.

Whenever a command needs a magazine (`new issue`, `list issues`, `delete ...`,
`generate issue`), the CLI shows a **Current magazine** panel with its name,
directory, prompt file, issue count and editorial prompt.

### Self-check

`python -m aem self-check` tests agains your `.env`:

```bash
python -m aem self-check
python -m aem self-check --timeout 10
```

It checks the endpoint (`AEM_BASE_URL`), the interviewer/writer/metadata/
research model IDs, the author and format prompt directories, the PydanticAI
web-fetch helper, and the SQLite database. Missing models are reported as
warnings because LM Studio may load them on demand. If
`AEM_BASE_URL` has no path, `/v1` is appended automatically; custom paths are
preserved as-is. The timeout defaults to `AEM_CHECK_TIMEOUT` (5 seconds).

### Generation timeout

Each writer/interviewer request has a per-attempt deadline:

| Setting | Default | Meaning |
| --- | --- | --- |
| `AEM_GENERATION_TIMEOUT` | `1800` | Seconds allowed for one model request. Raise it on slow hardware (an 8 GB VRAM machine may need 3600 or more). |
| `AEM_GENERATION_RETRIES` | `0` | Retries per request. Keep `0`: retrying a timeout restarts the whole article from scratch. |

Both are passed to PydanticAI as model settings. Without them the OpenAI SDK
uses a 600-second timeout and retries twice, so a long local generation is
silently cut off after 30 minutes and the pipeline reports
`ModelTimeoutError` (visible in `generation.log` even though LM Studio keeps
generating). If your articles take longer, increase `AEM_GENERATION_TIMEOUT`.

### Research

When an article has URL sources, the research step fetches each URL with
PydanticAI's local web-fetch helper and asks the research model for one
summary per URL. It writes `research-NN.md` next to `generation.log` and
passes the successful summaries to the writer. Articles with only keywords
skip research.

| Setting | Default | Meaning |
| --- | --- | --- |
| `AEM_RESEARCH_MODEL` | `AEM_INTERVIEWER_MODEL` | Model used for per-URL summaries. |
| `AEM_RESEARCH_TIMEOUT` | `30` | Per-URL fetch timeout in seconds. |
| `AEM_RESEARCH_MAX_CHARS` | `20000` | Page characters sent to the model per URL. |
| `AEM_RESEARCH_TEMPERATURE` | `0.0` | Sampling temperature; low values stay closer to the source. |
| `AEM_RESEARCH_ALLOW_LOCAL_URLS` | `false` | Allow private/local URLs; keep false normally. |

Research is deterministic around the model: Python chooses the URLs, order,
truncation, headings and filename; Granite only summarizes one source at a
time. A failed fetch or summary is recorded in `research-NN.md` and does not
fail the issue. The built-in fetch uses PydanticAI's `web-fetch` extra
(installed by `requirements.txt`) and `markdownify`, so JavaScript-only pages
may still produce little text.

### Logging

`AEM_LOG_LEVEL` sets the console and file log threshold:

| Level | Content |
| --- | --- |
| `ERROR` | Exceptions only. |
| `WARNING` | Missing or unverifiable information. |
| `INFO` | Mapper assignments (topic, author, format), active agent, writer/interviewer prompts, research URL/prompt sizes, step durations, high-level pipeline steps. Default. |
| `DEBUG` | Everything else: full research prompts, model output, SQL operations. |

Each issue still writes `generation.log` in its working directory. The log
level applies to that file and to the Rich console output.

## Storage

- **SQLite database**: `data/aem.db` by default. Schema migrations are applied
  automatically at start-up and tracked in the `schema_migrations` table.
- **Magazines**: `data/library/<magazine-slug>/`. The editorial prompt lives in
  `magazine.md` at the magazine root and is read from disk on every generation.
  The CLI never edits it.
- **Issues**: `data/library/<magazine-slug>/<NNN>/`, where `NNN` is the
  zero-padded issue number. When an article has URL sources, its research
  notes are written to `research-NN.md` in that directory.
- **Author prompts**: `data/authors/<name>.md`. The filename stem is the author
  name; the file content is the voice prompt. Empty files are ignored.
- **Format prompts**: `data/formats/<name>.md`. Same rules as authors.
- **Disabled formats**: stored in the `disabled_formats` SQLite table. They
  stay in the catalog and are shown by `list formats`, but the mapper never
  draws them. Disabling is global and temporary; it affects future generation
  runs only.
- Generated Markdown is **not** stored in SQLite. Article prompts, topics,
  sources, chosen authors and formats are stored in SQLite. The HTML edition
  and image credits are filesystem artifacts as well.
- **HTML edition**: `issue-NNN.html` and `assets/` live in the issue directory.
  `assets/credits.json` records the selected Unsplash photos and their
  attribution; `assets/portraits/` contains copied author portraits. Optional
  local overrides are `assets/cover.*` and `assets/article-NN.*`.
- **Author profiles**: stable fake display names, inferred sex and portrait
  paths per author voice, stored in the `author_profiles` table so they never
  change between issues.
- **Article metadata**: title, subtitle, copied lead, per-article author
  blurb and portrait snapshot are stored in the `article_metadata` table.
- **Author portraits**: `data/authors/<name>-01.png` for male and
  `<name>-02.png` for female. The catalog loader ignores images.

Storage paths can be overridden with `AEM_DATA_DIR`, `AEM_LIBRARY_DIR`,
`AEM_AUTHORS_DIR`, `AEM_FORMATS_DIR` and `AEM_DB_PATH`. Unsplash search
responses are cached under `AEM_UNSPLASH_CACHE_DIR` (default
`<data>/cache/unsplash`).

## HTML5 edition

`python -m aem generate html` publishes an HTML5 reader next to the
Markdown issue:

```text
data/library/<magazine-slug>/<NNN>/
├── issue-001.md
├── issue-001.html
└── assets/
    ├── credits.json
    ├── portraits/
    │   └── portrait-01.png
    └── cover.jpg, article-01.jpg   # optional local overrides
```

The HTML uses a modern-minimal page layout:

- a full-page cover with the magazine name, issue number and article list;
- a contents page with subtitles, bylines and page numbers;
- an illustrated opener for each article, with the author portrait, byline and
  blurb;
- measured body pages with running heads and page numbers;
- inline `$...$` and block `$$...$$` LaTeX converted server-side to MathML;
- fenced code blocks highlighted server-side with Pygments;- two-page spreads on desktop, single pages on mobile, keyboard/arrow/swipe
  navigation, a contents jump, fullscreen, and **Save as PDF** with one
  magazine page per A4 PDF page.

CSS and JavaScript are inline, so the edition opens directly from `file://`
without a server. MathML and Pygments styling are generated locally; no
KaTeX/MathJax CDN or external font is required. Stock photos are the only
resource that needs a network connection unless you provide local overrides.
Math delimiters should be compact (`$t_2$`, not `$ t_2 $`) so currency amounts
such as `$5` and `$10` stay literal.

Click **PDF** in the controls (or press `P`) and choose “Save as PDF” in the
browser print dialog. The print edition maps each paginated magazine page to
exactly one A4 PDF page; it does not re-paginate or include the two-page spread
as a single sheet.

### Unsplash

The optional Unsplash integration uses the public search API:

```dotenv
AEM_UNSPLASH_ACCESS_KEY=your-access-key
# AEM_UNSPLASH_TIMEOUT=10
# AEM_UNSPLASH_CACHE_DIR=data/cache/unsplash
```

Only the **Access Key** is needed. The Secret Key is for OAuth flows and should
not be placed in this project. Unsplash's API guidelines require the app to:

- hotlink the image URLs returned by the API (the edition never copies Unsplash
  photos into `assets/`);
- trigger each selected photo's download endpoint;
- credit the photographer and Unsplash with UTM links.

Those credits appear on the cover, beside each illustration and in the
colophon. Search responses are cached for 24 hours under
`data/cache/unsplash/`. Demo applications are limited to 50 requests/hour;
`credits.json` prevents repeated searches when you rebuild the same issue.

If the key is missing, rejected, rate-limited or the network is down, the
edition is still published with designed placeholders. Use
`python -m aem generate html --no-images` to skip Unsplash deliberately.

### Local image overrides

To make an issue fully offline, download images yourself from Unsplash (or use
your own) and place them at:

```text
assets/cover.jpg
assets/article-01.jpg
assets/article-02.png
```

The renderer prefers these files over Unsplash for the matching slot. Supported
extensions are `.jpg`, `.jpeg`, `.png`, `.webp` and `.avif`.

### Rebuilding

Re-run `generate html` after changing the template or adding overrides. It
reuses the photo URLs in `assets/credits.json`; pass `--refresh-images` to
search Unsplash again, or `--cover-query "..."` to choose a different cover
topic. Rebuilding never calls an LLM.

## Article prompt consolidation

For every article the writer receives exactly this prompt shape:

```text
Write an article about {topic} ({keywords}).
You write as {author.prompt}.
Main sources (visit websites): {sources}
The article should follow this format: {format.prompt}
The article should also follow the editorial requirements: {magazine.prompt}
```

`topic` and `keywords` come from the mapper (first input keyword as topic, all
input keywords as keywords; URL hosts are used when only URLs were supplied).
`sources` combines the user's URLs and keywords, and the author/format/magazine
prompts come from their respective files. When URLs are present, the
`ResearchStep` fetches and summarizes them first and appends the successful
summaries to the writer prompt; otherwise the URLs are forwarded as
references.

## Pipeline composition

The pipeline is composed in Python in `aem/cli.py`; there is no external
configuration format. `PipelineSteps` holds the mapper, the ordered per-article
steps and the reducer:

```python
PipelineSteps(
    mapper=MapperNotAgent(),
    article_steps=(
        ResearchStep(PydanticResearchAgent(settings)),
        WriteStep(
            routes=(
                ArticleRoute(interviewer, frozenset({"interview"})),
                ArticleRoute(writer),
            )
        ),
        MetadataStep(MetadataAgent()),
    ),
    reducer=NotAgent(concatenate_articles, name="reducer"),
)
```

Each per-article step receives and returns an `ArticleContext`, so steps can be
inserted, removed or reordered without changing the pipeline engine. The
writer receives a `WriteRequest` containing the planned `ArticleTask` and any
research notes produced by an earlier `ResearchStep`.

`ResearchStep` fetches every URL in `ArticleTask.urls` sequentially, calls the
research model once per URL, writes `research-NN.md` atomically, and passes
only successful summaries to the writer. The model never chooses sources,
their order, headings or filenames.

`MetadataAgent` runs after each article is written. It extracts the title
and lead deterministically from the draft (the lead is a copy: the article
keeps its opening paragraph), generates the subtitle and the **per-article
author blurb** with the metadata model (`AEM_METADATA_MODEL`, Granite 4 tiny
by default), and assigns a stable fake display name cached per author voice
in the `author_profiles` table. The name stays stable. Its implied sex is
inferred from the name, then the matching portrait is selected:
`<author>-01.png` for male, `<author>-02.png` for female. The blurb is
generated for each article from its title and topic rather than cached per
author. The subtitle and copied lead are stored but not rendered; the reducer
renders the portrait, byline and blurb, so the lead never appears twice. A
deterministic fallback covers every metadata field when the model call fails,
so enrichment never fails an issue; the fallback blurb also mentions the
article topic.

## Default author and format stubs

The repository ships these stubs:

- `data/authors/it-teacher.md`
- `data/authors/golden-retriever.md`
- `data/authors/detective.md`
- `data/authors/socratic-cat.md`
- `data/authors/tinkerer.md`
- `data/formats/terminology.md`
- `data/formats/deep-dive.md`
- `data/formats/interview.md`

Each author can ship `<name>-01.png` (male portrait) and `<name>-02.png`
(female portrait). The metadata agent infers the byline's sex from the
generated name and uses the matching file.

When the random mapper selects the `interview` format, the pipeline routes that
article to the IBM Granite Interviewer Agent instead of the Gemma Writer Agent.
Add or remove files to change the catalogs; no database change is needed.

## Tests

The tests use fake agents and do not need LM Studio:

```bash
python -m unittest discover -s tests -v
```

They cover migrations, storage, prompt consolidation, issue/article
transactions, cascade deletion, random mapper draws, format exhaustion,
interviewer routing, per-article step ordering, deterministic research
fetching/summarizing, research-to-writer handoff, metadata pass-through,
dry-run behavior, linear ordering, reducer
concatenation, log-level filtering, status transitions, failure handling,
HTML article parsing and escaping, image fallbacks, local overrides, and the
Unsplash search/cache/attribution client.

## Docker

```bash
docker build -t aem-prototype .
docker run --rm -it \
  -v aem-data:/data \
  -e AEM_BASE_URL=http://host.docker.internal:1234/v1 \
  aem-prototype list magazines
```

The image entrypoint is `python -m aem`; `list magazines` is appended as CLI
arguments. No console script is installed in the image.

Author and format prompts are baked into the image at `/app/prompts/authors`
and `/app/prompts/formats`. Mount a directory over them if you want to edit the
catalogs without rebuilding. On Linux, `host.docker.internal` may need
`--add-host=host.docker.internal:host-gateway`.
