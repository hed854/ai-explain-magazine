# Guide de personnalisation 🇫🇷

[🇬🇧 English version](customization-en.md)

Ce guide couvre les éléments d'un numéro que vous contrôlez : prompts, voix
d'auteurs, formats, portraits, ligne éditoriale et pipeline lui-même.

## Catalogues de prompts

Les prompts d'auteurs et de formats sont de simples fichiers texte ; **le nom
du fichier (sans extension) est le nom du catalogue**, et le contenu du
fichier est le prompt.

| Catalogue | Répertoire | Exemple |
| --- | --- | --- |
| Auteurs (voix) | `data/authors/<nom>.md` | `data/authors/detective.md` |
| Formats | `data/formats/<nom>.md` | `data/formats/deep-dive.md` |

Règles :

- Les fichiers vides sont ignorés.
- Les fichiers non vides sans suffixe ou avec les suffixes `.md`, `.markdown`,
  `.txt` et `.prompt` sont chargés.
- Les images (par exemple les portraits d'auteurs) sont ignorées par le
  chargeur de catalogue.
- Ajouter, renommer ou supprimer un fichier change le catalogue ; aucune
  modification de la base n'est nécessaire.
- Les formats étant tirés sans remise, un numéro ne peut pas dépasser le
  nombre de fichiers de formats non vides.

Le dépôt fournit ces stubs :

- `data/authors/it-teacher.md`
- `data/authors/golden-retriever.md`
- `data/authors/detective.md`
- `data/authors/socratic-cat.md`
- `data/authors/tinkerer.md`
- `data/formats/terminology.md`
- `data/formats/deep-dive.md`
- `data/formats/interview.md`

## Portraits et bylines d'auteurs

Chaque auteur peut fournir deux portraits :

- `<auteur>-01.png` pour une byline masculine,
- `<auteur>-02.png` pour une byline féminine.

L'étape metadata génère un nom humain plausible une fois par voix d'auteur, le
stocke dans la table `author_profiles` et en déduit le sexe implicite. Le
portrait correspondant est ensuite sélectionné. Le nom reste stable d'un
numéro à l'autre. Si le fichier de prompt de l'auteur change, le profil stocké
est conservé et un avertissement est journalisé. Les profils hérités sont
complétés à la première utilisation.

La biographie d'auteur est générée pour chaque article à partir de son titre
et de son sujet ; elle n'est pas mise en cache par auteur. Chaque champ de
métadonnées dispose d'un repli déterministe, donc un échec d'enrichissement ne
fait jamais échouer un numéro.

## Le prompt éditorial du magazine

Chaque magazine possède un prompt éditorial dans
`data/library/<magazine-slug>/magazine.md`. Il est relu depuis le disque à
chaque génération et n'est jamais modifié par le CLI — le fichier vous
appartient.

## Comment le prompt du writer est consolidé

Pour chaque article, le writer reçoit exactement cette forme de prompt :

```text
Write an article about {topic} ({keywords}).
You write as {author.prompt}.
Main sources (visit websites): {sources}
The article should follow this format: {format.prompt}
The article should also follow the editorial requirements: {magazine.prompt}
```

`topic` et `keywords` viennent du mapper (premier mot-clé fourni comme topic,
tous les mots-clés comme keywords ; les hôtes d'URL sont utilisés lorsque
seules des URLs ont été fournies). `sources` combine les URLs et mots-clés de
l'utilisateur. Lorsque des URLs sont présentes, `ResearchStep` les récupère et
les résume d'abord, puis ajoute les résumés réussis au prompt du writer ;
sinon les URLs sont transmises comme références.

La construction des prompts vit dans `aem/prompts.py`
(`build_article_prompt` / `format_sources`). Gardez-la à cet endroit.

## Routage des formats

`WriteStep` route le format `interview` vers l'Interviewer Agent (IBM Granite)
et tous les autres formats vers le Writer Agent (Gemma 12B QAT). Le routeur
est configuré avec des entrées `ArticleRoute` dans `aem/cli.py` ; une route de
repli (`formats=None`) est obligatoire.

Pour envoyer un autre format à l'interviewer, ajoutez son nom au frozenset :

```python
ArticleRoute(interviewer, frozenset({"interview", "dialogue"}))
```

## Composition du pipeline

Le pipeline est composé en Python dans `aem/cli.py` ; il n'existe pas de
format de configuration externe. `PipelineSteps` contient le mapper, les
étapes par article ordonnées et le reducer :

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

Chaque étape par article reçoit et retourne un `ArticleContext`, donc les
étapes peuvent être insérées, supprimées ou réordonnées sans modifier le moteur
du pipeline. Le writer reçoit une `WriteRequest` contenant l'`ArticleTask`
planifiée et les éventuelles notes de recherche produites par un
`ResearchStep` antérieur.

`ResearchStep` récupère séquentiellement chaque URL de `ArticleTask.urls`,
appelle le modèle de recherche une fois par URL, écrit `research-NN.md` de
façon atomique et ne transmet au writer que les résumés réussis. Le modèle ne
choisit jamais les sources, leur ordre, les titres ou les noms de fichiers.

## Ajouter une étape par article

1. Ajoutez ou choisissez une dataclass dans `aem/models.py` si de
   nouvelles entrées/sorties sont nécessaires.
2. Implémentez une étape avec `name`, `describe(context)` et
   `async run(context) -> ArticleContext` dans `aem/pipeline.py`.
3. Insérez-la dans `PipelineSteps.article_steps` dans `aem/cli.py`.
4. Ajoutez des tests avec des agents factices (voir
   `tests/test_pipeline.py`).

Gardez le pipeline séquentiel. Ne lancez pas les writers ou les appels de
métadonnées en parallèle, et ne laissez pas les étapes d'enrichissement
optionnel lever une exception : enregistrez un avertissement et utilisez un
repli.

## Répertoires et prompts externes

`data/authors/` et `data/formats/` sont des catalogues locaux. Dans Docker, les
prompts sont intégrés à l'image dans `/app/prompts/authors` et
`/app/prompts/formats` ; montez un répertoire par-dessus pour personnaliser les
catalogues sans reconstruire l'image. Voir
[technical-reference-fr.md](technical-reference-fr.md) pour les détails.
