# AEM Prototype 1

A local-first Markdown magazine generator. A small PydanticAI pipeline writes a
complete magazine issue from user-supplied sources — keywords and/or URLs —
using an OpenAI-compatible local server (LM Studio by default).

The pipeline is linear: a deterministic mapper assigns authors and formats,
each article runs a research → writing → metadata chain, and a deterministic
reducer assembles `issue-NNN.md`. Each model call finishes before the next one
starts, so an 8 GB VRAM machine is enough. An optional deterministic step then
publishes an HTML5 edition.

## Documentation

| Topic | English | Français |
| --- | --- | --- |
| Architecture, agents, design constraints | [Architecture](doc/architecture-en.md) | [Architecture](doc/architecture-fr.md) |
| Authors, formats, prompts, pipeline extension | [Customization](doc/customization-en.md) | [Personnalisation](doc/customization-fr.md) |
| Storage, configuration, HTML, Unsplash, tests, Docker | [Technical reference](doc/technical-reference-en.md) | [Référence technique](doc/technical-reference-fr.md) |

## Requirements

- Python 3.11+ (tested with 3.13).
- LM Studio, or any OpenAI-compatible endpoint, serving:
  - a writer model such as Gemma 12B QAT,
  - an interviewer model such as IBM Granite,
  - a research model such as IBM Granite (defaults to the interviewer model).
- No internet access is required by the app itself, except for:
  - the optional research step when an article has URL sources,
  - the optional Unsplash photo search used by the HTML edition.

## Install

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

The CLI is run with `python -m aem ...`.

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

The issue is written to `data/library/<magazine-slug>/<issue-number>/`, with
`issue-NNN.md`, the optional `issue-NNN.html` and `assets/`.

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
| `python -m aem generate issue --skip-check` | Skip the LM Studio reachability preflight. |
| `python -m aem generate html --no-images` | Skip Unsplash; use local overrides or placeholders. |
| `python -m aem generate html --refresh-images` | Search Unsplash again instead of reusing `assets/credits.json`. |
| `python -m aem generate html --cover-query "..."` | Override the automatic cover search. |
| `python -m aem generate html --open` | Open the generated edition in the default browser. |
| `python -m aem self-check` | Read `.env`, query the LM Studio `/models` endpoint, verify the configured models, prompt catalogs and database. Exits non-zero on errors. |

`--dry-run` only runs the deterministic mapper, so it does not need LM Studio.
Full generation runs the LM Studio reachability check first; use
`--skip-check` to bypass it.

Whenever a command needs a magazine (`new issue`, `list issues`, `delete ...`,
`generate issue`), the CLI shows a **Current magazine** panel with its name,
directory, prompt file, issue count and editorial prompt.

## Supplying sources

`new issue` asks for the number of articles, then for each article:

- **keywords** — used as the topic, the keyword list and the source
  references, and
- **URLs** — fetched and summarized by the research step before writing.

At least one of the two must be filled. A URL-only issue derives its topic and
keywords from the URL hosts. The mapper then assigns an author voice and a
format to every article.

## Generating an issue

`generate issue` runs the pipeline sequentially:

1. the mapper draws authors and formats;
2. for each article, in order: research (if URLs), writing, metadata;
3. the reducer assembles `issue-NNN.md`.

The issue status moves from `draft` to `generating`, then to `generated` (with
`generated_at`) or `failed` on error. Regenerating an already-generated issue
asks for confirmation.

## Self-check

`python -m aem self-check` tests against your `.env`:

```bash
python -m aem self-check
python -m aem self-check --timeout 10
```

It checks the endpoint (`AEM_BASE_URL`), the interviewer/writer/metadata/
research model IDs, the author and format prompt directories, the PydanticAI
web-fetch helper, and the SQLite database. Missing models are reported as
warnings because LM Studio may load them on demand. If `AEM_BASE_URL` has no
path, `/v1` is appended automatically; custom paths are preserved as-is. The
timeout defaults to `AEM_CHECK_TIMEOUT` (5 seconds).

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

## Publishing the HTML edition

Those credits appear on the cover, beside each illustration and in the
colophon. Search responses are cached for 24 hours under
`data/cache/unsplash/`. Demo applications are limited to 50 requests/hour;
`credits.json` prevents repeated searches when you rebuild the same issue.

If the key is missing, rejected, rate-limited or the network is down, the
edition is still published with designed placeholders. Use
`python -m aem generate html --no-images` to skip Unsplash deliberately.

## Tests and Docker

```bash
python -m unittest discover -s tests -v
```

```bash
docker build -t aem-prototype .
docker run --rm -it \
  -v aem-data:/data \
  -e AEM_BASE_URL=http://host.docker.internal:1234/v1 \
  aem-prototype list magazines
```

See the [technical reference](doc/technical-reference-en.md) for logging,
storage details and Docker notes.
