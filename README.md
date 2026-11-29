# AEM Prototype 1

A local-first Markdown magazine generator. A magazine issue is written by a
small PydanticAI pipeline running against an OpenAI-compatible local server
(LM Studio by default):

1. **Mapper agent** (IBM Granite) reads the sources of every requested article,
   derives a topic and keywords, and picks an author voice and an article
   format for each one.
2. **Writer agents** (Gemma 12B QAT) each write one article from a consolidated
   article prompt. They run **sequentially**, never in parallel.
3. **Reducer** is a deterministic `NotAgent`: it implements the same minimal
   `await agent.run(input).output` interface as a PydanticAI agent but simply
   concatenates the article Markdown. No LLM is involved.

The pipeline is deliberately linear: `mapper -> writer 1 -> ... -> writer N ->
reducer`. This keeps the memory footprint suitable for an 8 GB VRAM machine.

## Requirements

- Python 3.11+ (tested with 3.13)
- LM Studio (or any OpenAI-compatible endpoint) serving:
  - a mapper model such as IBM Granite,
  - a writer model such as Gemma 12B QAT.
- No internet access is required by the app itself.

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
AEM_MAPPER_MODEL=ibm/granite-3.3-8b-instruct
AEM_WRITER_MODEL=google/gemma-3-12b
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
```

The final issue is written to:

```
data/library/<magazine-slug>/<issue-number>/
├── issue-001.md      # final Markdown magazine
└── generation.log    # generation log (appended on each run)
```

## Commands

| Command | Description |
| --- | --- |
| `python -m aem new magazine` | Ask for a name, create the magazine directory and a blank `magazine.md`. |
| `python -m aem new issue` | Choose a magazine then the number of articles. For each article, enter keywords and/or URLs. At least one list must be filled. |
| `python -m aem list magazines` | Show each magazine, its prompt file and its editorial prompt. |
| `python -m aem list issues` | Show issue number, status, working directory, sources, chosen authors and formats. |
| `python -m aem list authors` | Show the author prompt catalog. |
| `python -m aem list formats` | Show the article format prompt catalog. |
| `python -m aem delete issue` | Delete an issue's database rows and working directory, after a warning. |
| `python -m aem delete magazine` | Delete a magazine, all its issues from the database and the whole directory, after a big warning. |
| `python -m aem generate issue` | Run the mapper, then each writer sequentially, then concatenate the articles. |
| `python -m aem generate issue --dry-run` | Run only the mapper and print the consolidated article prompts. Writes no file and changes nothing in the database. |
| `python -m aem self-check` | Read `.env`, query the LM Studio `/models` endpoint, verify the configured models, prompt catalogs and database. Exits non-zero on errors. |

`--dry-run` still needs the mapper model because choosing author voices and
formats is the mapper's job. Generation runs the LM Studio reachability check
first; use `--skip-check` to bypass it.

Whenever a command needs a magazine (`new issue`, `list issues`, `delete ...`,
`generate issue`), the CLI shows a **Current magazine** panel with its name,
directory, prompt file, issue count and editorial prompt.

### Self-check

`python -m aem self-check` tests agains your `.env`:

```bash
python -m aem self-check
python -m aem self-check --timeout 10
```

It checks the endpoint (`AEM_BASE_URL`), the mapper/writer model IDs, the
author and format prompt directories, and the SQLite database. Missing models
are reported as warnings because LM Studio may load them on demand. If
`AEM_BASE_URL` has no path, `/v1` is appended automatically; custom paths are
preserved as-is. The timeout defaults to `AEM_CHECK_TIMEOUT` (5 seconds).

### Logging

`AEM_LOG_LEVEL` sets the console and file log threshold:

| Level | Content |
| --- | --- |
| `ERROR` | Exceptions only. |
| `WARNING` | Missing or unverifiable information. |
| `INFO` | Mapper decisions (topic, author, format), active agent, high-level pipeline steps. Default. |
| `DEBUG` | Everything else: prompts, model output, SQL operations. |

Each issue still writes `generation.log` in its working directory. The log
level applies to that file and to the Rich console output.

## Storage

- **SQLite database**: `data/aem.db` by default. Schema migrations are applied
  automatically at start-up and tracked in the `schema_migrations` table.
- **Magazines**: `data/library/<magazine-slug>/`. The editorial prompt lives in
  `magazine.md` at the magazine root and is read from disk on every generation.
  The CLI never edits it.
- **Issues**: `data/library/<magazine-slug>/<NNN>/`, where `NNN` is the
  zero-padded issue number.
- **Author prompts**: `data/authors/<name>.md`. The filename stem is the author
  name; the file content is the voice prompt. Empty files are ignored.
- **Format prompts**: `data/formats/<name>.md`. Same rules as authors.
- Generated Markdown is **not** stored in SQLite. Article prompts, topics,
  sources, chosen authors and formats are stored in SQLite.

Storage paths can be overridden with `AEM_DATA_DIR`, `AEM_LIBRARY_DIR`,
`AEM_AUTHORS_DIR`, `AEM_FORMATS_DIR` and `AEM_DB_PATH`.

## Article prompt consolidation

For every article the writer receives exactly this prompt shape:

```text
Write an article about {topic} ({keywords}).
You write as {author.prompt}.
Main sources (visit websites): {sources}
The article should follow this format: {format.prompt}
The article should also follow the editorial requirements: {magazine.prompt}
```

`topic` and `keywords` come from the mapper, `sources` combines the user's URLs
and keywords, and the author/format/magazine prompts come from their respective
files. The URLs are forwarded as references; this prototype does not scrape the
pages itself.

## Default author and format stubs

The repository ships the stubs from the specification:

- `data/authors/it-teacher.md`
- `data/authors/golden-retriever.md`
- `data/formats/terminology.md`
- `data/formats/deep-dive.md`

Add or remove files to change the catalogs; no database change is needed.

## Tests

The tests use fake agents and do not need LM Studio:

```bash
python -m unittest discover -s tests -v
```

They cover migrations, storage, prompt consolidation, issue/article
transactions, cascade deletion, dry-run behavior, linear writer ordering,
reducer concatenation, log-level filtering, status transitions and failure
handling.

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
