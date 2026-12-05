# Technical Reference 🇬🇧

[🇫🇷 Version française](technical-reference-fr.md)

This reference covers storage, configuration, logging, the HTML edition,
Unsplash, tests and Docker. For the pipeline itself, see
[architecture-en.md](architecture-en.md); for prompts and catalogs, see
[customization-en.md](customization-en.md).

## Storage reference

Default layout (all paths overridable via environment variables):

```text
data/
├── aem.db                         # SQLite: magazines, issues, articles, plans, profiles, metadata
├── authors/<name>.md              # filename stem = author name, content = voice prompt
├── formats/<name>.md              # filename stem = format name, content = format prompt
└── library/<magazine-slug>/
    ├── magazine.md                # editorial prompt, read fresh at each generation
    └── <NNN>/
        ├── issue-NNN.md           # final Markdown (not in the database)
        ├── issue-NNN.html         # HTML5 edition (after generate html)
        ├── research-NN.md         # per-article URL summaries (if URLs supplied)
        ├── assets/
        │   ├── credits.json       # Unsplash/local image credits
        │   ├── portraits/         # copied author portraits
        │   └── cover.*, article-NN.*  # optional local overrides
        └── generation.log         # recreated at the start of each generation
```

- **SQLite database**: `data/aem.db` by default. Schema migrations are applied
  automatically at start-up and tracked in the `schema_migrations` table.
  Migrations are **append-only**: add a new `Migration` entry to `MIGRATIONS`
  in `aem/db.py`; never edit an applied migration.
- **Magazines**: `data/library/<magazine-slug>/`. The editorial prompt lives in
  `magazine.md` at the magazine root and is read from disk on every generation.
- **Issues**: `data/library/<magazine-slug>/<NNN>/`, where `NNN` is the
  zero-padded issue number.
- **Author prompts**: `data/authors/<name>.md`. The filename stem is the author
  name; the file content is the voice prompt.
- **Format prompts**: `data/formats/<name>.md`. Same rules as authors.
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
- **Article metadata**: title, subtitle, copied lead, per-article author blurb
  and portrait snapshot are stored in the `article_metadata` table.
- **Author portraits**: `data/authors/<name>-01.png` for male and
  `<name>-02.png` for female. The catalog loader ignores images.

The tables are `magazines`, `issues`, `articles`, `schema_migrations`,
`author_profiles` and `article_metadata`. Deletion always goes through
`storage.remove_tree`, which refuses paths outside the library root; keep that
guard. Final writes use `write_text_atomic` (temp file + `os.replace`); binary
and copy helpers are `write_bytes_atomic` and `copy_file_atomic`.

## Configuration reference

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

PydanticAI model settings forward `timeout` and `max_retries`. Without this,
the OpenAI SDK's 600 s default would silently cut off local generation.

## Research settings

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

## Generation timeouts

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

## Logging

`AEM_LOG_LEVEL` sets the console and file log threshold:

| Level | Content |
| --- | --- |
| `ERROR` | Exceptions only. |
| `WARNING` | Missing or unverifiable information. |
| `INFO` | Mapper assignments (topic, author, format), active agent, writer/interviewer prompts, research URL/prompt sizes, step durations, high-level pipeline steps. Default. |
| `DEBUG` | Everything else: full research prompts, model output, SQL operations. |

`configure_logging` attaches a `RichHandler` and, for real generation, a file
handler to the `aem` logger. Each issue writes `generation.log` in its working
directory; the log is truncated and recreated at the start of each run. The
log level applies to that file and to the Rich console output.

## HTML5 edition

`python -m aem generate html` publishes an HTML5 reader next to the Markdown
issue:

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

The publisher is deterministic and never calls an LLM. It reads
`issue-NNN.md`, loads the article rows and `article_metadata`, splits the
Markdown at the known article titles, strips the reducer's
portrait/byline/blurb block, and renders the HTML edition. Publication
failures raise `HtmlPublishError` and do not change the issue status.

The layout includes:

- a full-page cover with the magazine name, issue number and article list;
- a contents page with subtitles, bylines and page numbers;
- an illustrated opener for each article, with the author portrait, byline and
  blurb;
- measured body pages with running heads and page numbers;
- inline `$...$` and block `$$...$$` LaTeX converted server-side to MathML;
- fenced code blocks highlighted server-side with Pygments;
- two-page spreads on desktop, single pages on mobile, keyboard/arrow/swipe
  navigation, a contents jump, fullscreen, and **Save as PDF** with one
  magazine page per A4 PDF page.

CSS and JavaScript are inline, so the edition opens directly from `file://`
without a server. MathML and Pygments styling are generated locally; no
KaTeX/MathJax CDN or external font is required. Stock photos are the only
resource that needs a network connection unless you provide local overrides.
Math delimiters should be compact (`$t_2$`, not `$ t_2 $`) so currency amounts
such as `$5` and `$10` stay literal.

Click **PDF** in the controls (or press `P`) and choose "Save as PDF" in the
browser print dialog. The print edition maps each paginated magazine page to
exactly one A4 PDF page; it does not re-paginate or include the two-page spread
as a single sheet.

The template files are package data under `aem/templates/` (`issue.css`,
`issue.js`). Keep them there.

## Unsplash integration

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
`--no-images` to skip Unsplash deliberately.

## Local image overrides

To make an issue fully offline, download images yourself from Unsplash (or use
your own) and place them at:

```text
assets/cover.jpg
assets/article-01.jpg
assets/article-02.png
```

The renderer prefers these files over Unsplash for the matching slot. Supported
extensions are `.jpg`, `.jpeg`, `.png`, `.webp` and `.avif`.

## Rebuilding the HTML edition

Re-run `generate html` after changing the template or adding overrides. It
reuses the photo URLs in `assets/credits.json`; pass `--refresh-images` to
search Unsplash again, or `--cover-query "..."` to choose a different cover
topic. Rebuilding never calls an LLM.

## Tests

The tests use fake agents and do not need LM Studio or network access:

```bash
python -m unittest discover -s tests -v
```

They cover migrations, storage, prompt consolidation, issue/article
transactions, cascade deletion, random mapper draws, format exhaustion,
interviewer routing, per-article step ordering, deterministic research
fetching/summarizing, research-to-writer handoff, metadata pass-through,
dry-run behavior, linear ordering, reducer concatenation, log-level filtering,
status transitions, failure handling, HTML article parsing and escaping,
image fallbacks, local overrides, and the Unsplash search/cache/attribution
client.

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
