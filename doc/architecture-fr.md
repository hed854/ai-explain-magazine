# Vue d'ensemble de l'architecture 🇫🇷

[🇬🇧 English version](architecture-en.md)

AEM Prototype 1 est un générateur de magazine Markdown local-first. Un petit
pipeline PydanticAI écrit un numéro complet à partir de sources fournies par
l'utilisateur, en interrogeant un serveur local compatible OpenAI (LM Studio
par défaut).

## Le pipeline en un coup d'œil

```mermaid
flowchart TD
    Sources["Sources utilisateur<br/>mots-clés et/ou URLs"] --> Mapper["Mapper<br/>(déterministe, NotAgent)"]
    Mapper --> A1["Article 1<br/>Research → Write → Metadata"]
    Mapper --> A2["Article 2<br/>Research → Write → Metadata"]
    Mapper --> AN["Article N<br/>Research → Write → Metadata"]
    A1 --> Reducer["Reducer<br/>(déterministe, NotAgent)"]
    A2 --> Reducer
    AN --> Reducer
    Reducer --> Markdown["issue-NNN.md"]
    Markdown --> HTML["generate html<br/>(déterministe, sans LLM)"]
    HTML --> Output["issue-NNN.html + assets/"]
```

Le pipeline est délibérément linéaire :

```text
mapper -> étapes article 1 -> ... -> étapes article N -> reducer
```

Les writers ne tournent jamais en parallèle. Chaque appel modèle doit se
terminer avant le suivant, ce qui maintient l'empreinte mémoire adaptée à une
machine de ~8 Go de VRAM.

## Les étapes

### 1. Mapper — déterministe (`MapperNotAgent`)

- Lit les articles du numéro, le catalogue d'auteurs et le catalogue de
  formats.
- Topic = premier mot-clé fourni (ou hôte de la première URL).
- Keywords = tous les mots-clés fournis (ou hôtes des URLs).
- Tire les voix d'auteurs **avec remise** (la même voix peut signer deux
  articles).
- Tire les formats **sans remise**.
- Échoue avec une erreur claire (`MapperError`) si le numéro compte plus
  d'articles que de formats disponibles.
- Produit un `MagazinePlan` contenant le titre du numéro et les articles
  planifiés.

### 2. Chaîne d'étapes par article

Chaque étape reçoit et retourne un `ArticleContext` (`task`, `research`,
`draft`, `metadata`, `issue_directory`). La chaîne par défaut est :

- **`ResearchStep`** — pour chaque URL source, récupère la page de façon
  déterministe, puis demande à Granite un résumé par URL. Les résumés réussis
  sont écrits dans `research-NN.md` et ajoutés au prompt du writer. Les
  articles sans URL sautent cette étape. Un échec de recherche est enregistré
  mais ne fait jamais échouer le numéro.
- **`WriteStep`** — route le format `interview` vers l'**Interviewer Agent**
  (IBM Granite) et tous les autres formats vers le **Writer Agent**
  (Gemma 12B QAT). Le routage passe par `ArticleRoute` ; une route de repli
  (`formats=None`) est obligatoire.
- **`MetadataStep`** — exécute le **Metadata Agent** (Granite 4 tiny par
  défaut) après la rédaction. Il extrait le titre et le lead de façon
  déterministe, génère le sous-titre et la **biographie d'auteur propre à
  l'article**, et attribue une **byline stable** générée une fois par voix
  d'auteur puis persistée. Le sexe implicite du nom détermine le portrait
  utilisé.

### 3. Reducer — déterministe (`concatenate_articles`)

- Écrit un H1 avec le nom du magazine et le numéro du numéro.
- Rend chaque article avec son portrait, `*By {display_name}*` et sa
  biographie.
- Pour les interviews, remplace le marqueur `**Journalist:**` en début de
  ligne par `**{display_name}:**` (le code entre blocs délimités n'est pas
  touché).
- N'affiche ni le sous-titre ni le lead copié : l'article conserve déjà son
  paragraphe d'ouverture, et ces champs sont réservés à un futur sommaire.
- Écrit le Markdown final de façon atomique dans `issue-NNN.md`.

## Contrat des agents

Toutes les étapes du pipeline implémentent la même interface minimale :

```python
await agent.run(request) -> AgentResult[output]
```

- `NotAgent` encapsule une fonction pure synchrone pour les étapes
  déterministes (mapper, reducer).
- `PydanticAgent` adapte un agent PydanticAI : journalisation du prompt en
  INFO et de la sortie en DEBUG, suppression d'une éventuelle clôture
  Markdown, gestion d'une erreur si la sortie est vide.
- `ResearchAgent` orchestre la récupération déterministe et un appel modèle
  par URL.
- Le Metadata Agent utilise `NativeOutput` + validateurs de sortie (pas de
  function tools) avec `retries=2`.

## Contraintes de conception

- **Le pipeline est linéaire et séquentiel.** Les writers ne tournent jamais
  en parallèle ; chaque appel modèle doit se terminer avant le suivant.
- **`spec.md` est le brief d'origine, pas toujours la vérité actuelle.** Dans
  l'implémentation, le mapper et le reducer sont des `NotAgent` déterministes.
- **Le Markdown généré n'est jamais stocké dans SQLite.** Seules les
  métadonnées de magazines, numéros, articles, sources, plans et prompts
  vivent en base.
- **L'édition HTML est une étape déterministe de post-génération.** Ce n'est
  pas un agent et elle n'appelle jamais de LLM.
- **Les photos Unsplash sont liées à chaud, jamais ré-hébergées.**
- **Le prompt éditorial du magazine appartient à l'utilisateur.** Le CLI crée
  un `magazine.md` vide mais ne le modifie jamais.

## Rôles des modèles

| Variable | Défaut | Rôle |
| --- | --- | --- |
| `AEM_BASE_URL` | `http://localhost:1234/v1` | Endpoint compatible OpenAI (LM Studio). |
| `AEM_WRITER_MODEL` | `google/gemma-3-12b` | Formats d'articles classiques. |
| `AEM_INTERVIEWER_MODEL` | `ibm/granite-3.3-8b-instruct` | Format `interview`. |
| `AEM_RESEARCH_MODEL` | `AEM_INTERVIEWER_MODEL` | Un résumé par URL source. |
| `AEM_METADATA_MODEL` | `ibm/granite-4-h-tiny` | Byline, sous-titre, biographie. |

La référence de configuration complète se trouve dans
[technical-reference-fr.md](technical-reference-fr.md).

## Carte des modules

| Chemin | Responsabilité |
| --- | --- |
| `aem/__main__.py` | Point d'entrée `python -m aem`. |
| `aem/cli.py` | CLI argparse + Rich, gestionnaires de commandes, câblage du pipeline. |
| `aem/config.py` | `Settings.from_env()`, chemins par défaut, normalisation de l'URL de base. |
| `aem/models.py` | Dataclasses gelées et modèles de requêtes/résultats. |
| `aem/schemas.py` | Modèles Pydantic pour les sorties structurées. |
| `aem/agents.py` | Protocole agent, `NotAgent`, adaptateurs PydanticAI, mapper, recherche, writer, interviewer, metadata, helpers du reducer. |
| `aem/pipeline.py` | `MagazinePipeline`, chaîne `ArticleStep` par article, `ArticleRoute`, dry-run, transitions de statut. |
| `aem/prompts.py` | Templates de prompts article/recherche et instructions writer/interviewer. |
| `aem/research.py` | Récupération déterministe par URL, troncature et rendu de la recherche. |
| `aem/metadata.py` | Extraction déterministe titre/lead, validateurs, repli, hachage des prompts. |
| `aem/library.py` | Chargement des prompts d'auteurs/formats depuis les répertoires. |
| `aem/db.py` | Wrapper SQLite et migrations append-only. |
| `aem/storage.py` | Helpers de slug, suppression sûre d'arborescences, écritures atomiques. |
| `aem/logging_setup.py` | Console Rich + journalisation fichier par numéro. |
| `aem/self_check.py` | Vérifications configuration, stockage, LM Studio, catalogues, base, templates et Unsplash. |
| `aem/unsplash.py` | Recherche Unsplash, cache, sélection de photo, déclenchement du téléchargement, attribution. |
| `aem/html_magazine.py` | Parsing Markdown, assets/credits, rendu et publication HTML. |
| `aem/templates/` | CSS inline du magazine et JavaScript flipbook/pagination. |
| `tests/` | Suites `unittest` avec agents factices ; aucun réseau. |
