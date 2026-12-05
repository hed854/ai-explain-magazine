# Customization Guide 🇬🇧

[🇫🇷 Version française](customization-fr.md)

AEM can be easily customized. You can control: formats, portraits, 
the editorial line and the pipeline itself.

## Prompt catalogs

Author and format prompts are plain text files.

| Catalog | Directory | Example |
| --- | --- | --- |
| Authors | `data/authors/<name>.md` | `data/authors/detective.md` |
| Formats | `data/formats/<name>.md` | `data/formats/deep-dive.md` |

Rules:

- Empty files are ignored.
- Non-empty files with no suffix or the suffixes `.md`, `.markdown`, `.txt` and
  `.prompt` are loaded.
- Images (such as author portraits) are ignored by the catalog loader.
- Adding, renaming or removing files changes the catalog; no database change
  is needed.

## Author portraits and bylines

Each author can ship two portraits:

- `<author>-01.png` for male sex,
- `<author>-02.png` for female sex.

The metadata step generates a plausible human name once per author voice,
stores it in the `author_profiles` table, and infers its implied sex. The
matching portrait is then selected. The name is stable across issues.

## The magazine editorial prompt

Each magazine has an editorial prompt at
`data/library/<magazine-slug>/magazine.md`. It is read fresh from disk on every
generation and is never edited by the CLI — the file belongs to you.

## How the writer prompt is consolidated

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
`sources` combines the user's URLs and keywords. When URLs are present,
`ResearchStep` fetches and summarizes them first and appends the successful
summaries to the writer prompt; otherwise the URLs are forwarded as
references.

Prompt construction lives in `aem/prompts.py`
(`build_article_prompt` / `format_sources`).

## Format routing

`WriteStep` routes the `interview` format to the Interviewer Agent (IBM
Granite) and every other format to the Writer Agent (Gemma 4 QAT). The
router is configured with `ArticleRoute` entries in `aem/cli.py`; exactly one
fallback route (`formats=None`) is required.

## Pipeline composition

⚠️ In a future version of AEM, an UI will facilitate pipeline edition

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
research model once per URL, writes `research-xx.md` atomically, and passes
only successful summaries to the writer. The model never chooses sources,
their order, headings or filenames.

## Adding a per-article stage

1. Add or choose a dataclass in `aem/models.py` if new input/output is needed.
2. Implement a step with `name`, `describe(context)` and
   `async run(context) -> ArticleContext` in `aem/pipeline.py`.
3. Insert it into `PipelineSteps.article_steps` in `aem/cli.py`.
4. Add tests using fake agents (see `tests/test_pipeline.py`).

Keep the pipeline sequential. Do not run writers or metadata calls in
parallel, and do not let optional enrichment steps raise: record a warning and
fall back instead.

## Repositories and external prompts

`data/authors/` and `data/formats/` are local catalogs. In Docker, prompts are
baked into the image at `/app/prompts/authors` and `/app/prompts/formats`;
mount a directory over them to customize the catalogs without rebuilding. See
[technical-reference-en.md](technical-reference-en.md) for details.
