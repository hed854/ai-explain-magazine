# Customization Guide 🇬🇧

[🇫🇷 Version française](customization-fr.md)

This guide covers the parts of an issue you control: prompts, author voices,
formats, portraits, the editorial line and the pipeline itself.

## Prompt catalogs

Author and format prompts are plain text files; the **filename stem is the
catalog name**, and the file content is the prompt.

| Catalog | Directory | Example |
| --- | --- | --- |
| Authors (voices) | `data/authors/<name>.md` | `data/authors/detective.md` |
| Formats | `data/formats/<name>.md` | `data/formats/deep-dive.md` |

Rules:

- Empty files are ignored.
- Non-empty files with no suffix or the suffixes `.md`, `.markdown`, `.txt` and
  `.prompt` are loaded.
- Images (such as author portraits) are ignored by the catalog loader.
- Adding, renaming or removing files changes the catalog; no database change
  is needed.
- Because formats are drawn without replacement, an issue cannot exceed the
  number of non-empty format files.

The repository ships these stubs:

- `data/authors/it-teacher.md`
- `data/authors/golden-retriever.md`
- `data/authors/detective.md`
- `data/authors/socratic-cat.md`
- `data/authors/tinkerer.md`
- `data/formats/terminology.md`
- `data/formats/deep-dive.md`
- `data/formats/interview.md`

## Author portraits and bylines

Each author can ship two portraits:

- `<author>-01.png` for a male byline,
- `<author>-02.png` for a female byline.

The metadata step generates a plausible human name once per author voice,
stores it in the `author_profiles` table, and infers its implied sex. The
matching portrait is then selected. The name is stable across issues. If an
author prompt file changes, the stored profile is kept and a warning is
logged. Legacy profiles are backfilled on first use.

The per-article author blurb is generated for each article from its title and
topic; it is not cached per author. Every metadata field has a deterministic
fallback, so enrichment failures never fail an issue.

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
(`build_article_prompt` / `format_sources`). Keep it there.

## Format routing

`WriteStep` routes the `interview` format to the Interviewer Agent (IBM
Granite) and every other format to the Writer Agent (Gemma 12B QAT). The
router is configured with `ArticleRoute` entries in `aem/cli.py`; exactly one
fallback route (`formats=None`) is required.

To send another format to the interviewer, add its name to the frozenset:

```python
ArticleRoute(interviewer, frozenset({"interview", "dialogue"}))
```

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
