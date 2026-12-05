# Référence technique 🇫🇷

[🇬🇧 English version](technical-reference-en.md)

Cette référence couvre le stockage, la configuration, la journalisation,
l'édition HTML, Unsplash, les tests et Docker. Pour le pipeline lui-même, voir
[architecture-fr.md](architecture-fr.md) ; pour les prompts et catalogues, voir
[customization-fr.md](customization-fr.md).

## Référence du stockage

Arborescence par défaut (tous les chemins sont surchargeables par variables
d'environnement) :

```text
data/
├── aem.db                         # SQLite : magazines, numéros, articles, plans, profils, métadonnées
├── authors/<nom>.md               # nom du fichier = nom d'auteur, contenu = prompt de voix
├── formats/<nom>.md               # nom du fichier = nom de format, contenu = prompt de format
└── library/<magazine-slug>/
    ├── magazine.md                # prompt éditorial, relu à chaque génération
    └── <NNN>/
        ├── issue-NNN.md           # Markdown final (pas en base)
        ├── issue-NNN.html         # édition HTML5 (après generate html)
        ├── research-NN.md         # résumés d'URL par article (si URLs fournies)
        ├── assets/
        │   ├── credits.json       # crédits Unsplash/images locales
        │   ├── portraits/         # portraits d'auteurs copiés
        │   └── cover.*, article-NN.*  # surcharges locales optionnelles
        └── generation.log         # recréé au début de chaque génération
```

- **Base SQLite** : `data/aem.db` par défaut. Les migrations de schéma sont
  appliquées automatiquement au démarrage et suivies dans la table
  `schema_migrations`. Les migrations sont **append-only** : ajoutez une
  nouvelle entrée `Migration` dans `MIGRATIONS` de `aem/db.py` ; ne modifiez
  jamais une migration déjà appliquée.
- **Magazines** : `data/library/<magazine-slug>/`. Le prompt éditorial vit dans
  `magazine.md` à la racine du magazine et est relu depuis le disque à chaque
  génération.
- **Numéros** : `data/library/<magazine-slug>/<NNN>/`, où `NNN` est le numéro
  de numéro complété par des zéros.
- **Prompts d'auteurs** : `data/authors/<nom>.md`. Le nom du fichier est le nom
  de l'auteur ; le contenu est le prompt de voix.
- **Prompts de formats** : `data/formats/<nom>.md`. Mêmes règles que les
  auteurs.
- Le Markdown généré n'est **pas** stocké dans SQLite. Les prompts d'articles,
  topics, sources, auteurs et formats choisis sont stockés dans SQLite.
  L'édition HTML et les crédits d'images sont aussi des artefacts du système
  de fichiers.
- **Édition HTML** : `issue-NNN.html` et `assets/` vivent dans le répertoire du
  numéro. `assets/credits.json` enregistre les photos Unsplash sélectionnées et
  leur attribution ; `assets/portraits/` contient les portraits d'auteurs
  copiés. Les surcharges locales optionnelles sont `assets/cover.*` et
  `assets/article-NN.*`.
- **Profils d'auteurs** : faux noms d'affichage stables, sexe déduit et chemins
  de portraits par voix d'auteur, stockés dans la table `author_profiles` pour
  ne jamais changer entre les numéros.
- **Métadonnées d'articles** : titre, sous-titre, lead copié, biographie
  d'auteur par article et instantané du portrait sont stockés dans la table
  `article_metadata`.
- **Portraits d'auteurs** : `data/authors/<nom>-01.png` pour un homme et
  `<nom>-02.png` pour une femme. Le chargeur de catalogue ignore les images.

Les tables sont `magazines`, `issues`, `articles`, `schema_migrations`,
`author_profiles` et `article_metadata`. La suppression passe toujours par
`storage.remove_tree`, qui refuse les chemins hors de la racine de la
bibliothèque ; conservez cette garde. Les écritures finales utilisent
`write_text_atomic` (fichier temporaire + `os.replace`) ; les helpers binaires
et de copie sont `write_bytes_atomic` et `copy_file_atomic`.

## Référence de configuration

`Settings.from_env()` utilise `find_dotenv(usecwd=True)` et charge `.env`
depuis le répertoire de travail ou un parent.

| Variable | Défaut | Notes |
| --- | --- | --- |
| `AEM_BASE_URL` | `http://localhost:1234/v1` | Schéma manquant -> `http://` ; chemin manquant -> `/v1`. |
| `AEM_API_KEY` | `lm-studio` | Envoyé comme jeton bearer. |
| `AEM_INTERVIEWER_MODEL` | `ibm/granite-3.3-8b-instruct` | Utilisé pour le format `interview`. |
| `AEM_WRITER_MODEL` | `google/gemma-3-12b` | Utilisé pour tous les autres formats. |
| `AEM_METADATA_MODEL` | `ibm/granite-4-h-tiny` | Bylines, sous-titres, biographies. |
| `AEM_RESEARCH_MODEL` | `AEM_INTERVIEWER_MODEL` | Un résumé par URL source. |
| `AEM_RESEARCH_TIMEOUT` | `30` | Délai de récupération par URL, en secondes. |
| `AEM_RESEARCH_MAX_CHARS` | `20000` | Caractères de page envoyés au modèle de recherche. |
| `AEM_RESEARCH_TEMPERATURE` | `0.0` | Température d'échantillonnage des résumés. |
| `AEM_RESEARCH_ALLOW_LOCAL_URLS` | `false` | Autorise les URLs privées/locales ; gardez false normalement. |
| `AEM_TEMPERATURE` | défaut du modèle | Optionnel. |
| `AEM_GENERATION_TIMEOUT` | `1800` | Délai par tentative ; augmentez-le sur matériel lent. |
| `AEM_GENERATION_RETRIES` | `0` | Gardez 0 : réessayer après un timeout relance l'article. |
| `AEM_CHECK_TIMEOUT` | `5` | Timeout du self-check/preflight. |
| `AEM_LOG_LEVEL` | `INFO` | `ERROR`, `WARNING`, `INFO`, `DEBUG`. |
| `AEM_UNSPLASH_ACCESS_KEY` | vide | Optionnel. Clé de recherche publique ; ne jamais la committer. |
| `AEM_UNSPLASH_TIMEOUT` | `10` | Timeout des requêtes Unsplash, en secondes. |
| `AEM_UNSPLASH_CACHE_DIR` | `<data>/cache/unsplash` | Cache des réponses de recherche (24 h). |
| `AEM_DATA_DIR` | `data` | Base des autres chemins par défaut. |
| `AEM_LIBRARY_DIR` | `<data>/library` | Arborescences magazines/numéros. |
| `AEM_AUTHORS_DIR` | `<data>/authors` | Prompts d'auteurs. |
| `AEM_FORMATS_DIR` | `<data>/formats` | Prompts de formats. |
| `AEM_DB_PATH` | `<data>/aem.db` | Fichier SQLite. |

Les paramètres de modèle PydanticAI transmettent `timeout` et `max_retries`.
Sans cela, le délai par défaut de 600 s du SDK OpenAI couperait silencieusement
la génération locale.

## Paramètres de recherche

Lorsqu'un article a des URLs sources, l'étape de recherche récupère chaque URL
avec l'helper web-fetch local de PydanticAI et demande au modèle de recherche
un résumé par URL. Elle écrit `research-NN.md` à côté de `generation.log` et
transmet les résumés réussis au writer. Les articles avec seulement des
mots-clés sautent la recherche.

| Paramètre | Défaut | Signification |
| --- | --- | --- |
| `AEM_RESEARCH_MODEL` | `AEM_INTERVIEWER_MODEL` | Modèle utilisé pour les résumés par URL. |
| `AEM_RESEARCH_TIMEOUT` | `30` | Délai de récupération par URL, en secondes. |
| `AEM_RESEARCH_MAX_CHARS` | `20000` | Caractères de page envoyés au modèle par URL. |
| `AEM_RESEARCH_TEMPERATURE` | `0.0` | Température d'échantillonnage ; une valeur basse reste proche de la source. |
| `AEM_RESEARCH_ALLOW_LOCAL_URLS` | `false` | Autorise les URLs privées/locales ; gardez false normalement. |

La recherche est déterministe autour du modèle : Python choisit les URLs,
l'ordre, la troncature, les titres et le nom de fichier ; Granite ne résume
qu'une source à la fois. Un échec de récupération ou de résumé est enregistré
dans `research-NN.md` et ne fait pas échouer le numéro. La récupération
intégrée utilise l'extra `web-fetch` de PydanticAI (installé par
`requirements.txt`) et `markdownify`, donc les pages uniquement JavaScript
peuvent produire peu de texte.

## Délais de génération

Chaque requête writer/interviewer a un délai par tentative :

| Paramètre | Défaut | Signification |
| --- | --- | --- |
| `AEM_GENERATION_TIMEOUT` | `1800` | Secondes autorisées pour une requête modèle. Augmentez-le sur matériel lent (une machine à 8 Go de VRAM peut nécessiter 3600 ou plus). |
| `AEM_GENERATION_RETRIES` | `0` | Tentatives par requête. Gardez `0` : réessayer après un timeout relance tout l'article depuis le début. |

Les deux sont transmis à PydanticAI comme paramètres de modèle. Sans eux, le
SDK OpenAI utilise un timeout de 600 secondes et réessaie deux fois : une
génération locale longue est silencieusement coupée au bout de 30 minutes et le
pipeline remonte `ModelTimeoutError` (visible dans `generation.log` alors que
LM Studio continue de générer). Si vos articles prennent plus de temps,
augmentez `AEM_GENERATION_TIMEOUT`.

## Journalisation

`AEM_LOG_LEVEL` définit le seuil des journaux console et fichier :

| Niveau | Contenu |
| --- | --- |
| `ERROR` | Exceptions uniquement. |
| `WARNING` | Informations manquantes ou non vérifiables. |
| `INFO` | Affectations du mapper (topic, auteur, format), agent actif, prompts writer/interviewer, tailles URL/prompt de recherche, durées des étapes, grandes étapes du pipeline. Défaut. |
| `DEBUG` | Tout le reste : prompts de recherche complets, sortie du modèle, opérations SQL. |

`configure_logging` attache un `RichHandler` et, pour une génération réelle, un
handler fichier au logger `aem`. Chaque numéro écrit `generation.log` dans son
répertoire de travail ; le journal est tronqué et recréé au début de chaque
exécution. Le niveau s'applique à ce fichier et à la sortie console Rich.

## Édition HTML5

`python -m aem generate html` publie un lecteur HTML5 à côté du numéro
Markdown :

```text
data/library/<magazine-slug>/<NNN>/
├── issue-001.md
├── issue-001.html
└── assets/
    ├── credits.json
    ├── portraits/
    │   └── portrait-01.png
    └── cover.jpg, article-01.jpg   # surcharges locales optionnelles
```

L'éditeur est déterministe et n'appelle jamais de LLM. Il lit `issue-NNN.md`,
charge les lignes d'articles et `article_metadata`, découpe le Markdown aux
titres d'articles connus, retire le bloc portrait/byline/biographie du reducer
et rend l'édition HTML. Les échecs de publication lèvent `HtmlPublishError` et
ne changent pas le statut du numéro.

La mise en page comprend :

- une couverture pleine page avec le nom du magazine, le numéro et la liste
  des articles ;
- une page de sommaire avec sous-titres, bylines et numéros de page ;
- une ouverture illustrée pour chaque article, avec le portrait de l'auteur,
  la byline et la biographie ;
- des pages de corps mesurées avec titres courants et numéros de page ;
- le LaTeX inline `$...$` et bloc `$$...$$` converti côté serveur en MathML ;
- les blocs de code délimités colorés côté serveur avec Pygments ;
- des doubles pages sur ordinateur, des pages simples sur mobile, une
  navigation clavier/flèches/swipe, un saut au sommaire, le plein écran et
  **Save as PDF** avec une page du magazine par page A4 du PDF.

Le CSS et le JavaScript sont inline, donc l'édition s'ouvre directement depuis
`file://` sans serveur. Le style MathML et Pygments est généré localement ;
aucun CDN KaTeX/MathJax ni police externe n'est requis. Les photos de stock
sont la seule ressource nécessitant une connexion réseau, sauf si vous fournissez
des surcharges locales. Les délimiteurs mathématiques doivent être compacts
(`$t_2$`, pas `$ t_2 $`) pour que les montants comme `$5` et `$10` restent
littéraux.

Cliquez sur **PDF** dans les contrôles (ou appuyez sur `P`) puis choisissez
« Save as PDF » dans la boîte de dialogue d'impression du navigateur. L'édition
imprimée associe chaque page paginée du magazine à exactement une page A4 du
PDF ; elle ne repagine pas et n'inclut pas la double page comme une seule
feuille.

Les fichiers de template sont des données de paquet sous `aem/templates/`
(`issue.css`, `issue.js`). Gardez-les à cet endroit.

## Intégration Unsplash

L'intégration Unsplash optionnelle utilise l'API de recherche publique :

```dotenv
AEM_UNSPLASH_ACCESS_KEY=your-access-key
# AEM_UNSPLASH_TIMEOUT=10
# AEM_UNSPLASH_CACHE_DIR=data/cache/unsplash
```

Seule l'**Access Key** est nécessaire. La Secret Key sert aux flux OAuth et ne
doit pas être placée dans ce projet. Les règles de l'API Unsplash imposent à
l'application de :

- lier à chaud les URLs d'images renvoyées par l'API (l'édition ne copie jamais
  les photos Unsplash dans `assets/`) ;
- déclencher l'endpoint de téléchargement de chaque photo sélectionnée ;
- créditer le photographe et Unsplash avec des liens UTM.

Ces crédits apparaissent sur la couverture, à côté de chaque illustration et
dans le colophon. Les réponses de recherche sont mises en cache pendant 24
heures sous `data/cache/unsplash/`. Les applications de démonstration sont
limitées à 50 requêtes/heure ; `credits.json` évite de répéter les recherches
lorsque vous reconstruisez le même numéro.

Si la clé est absente, rejetée, limitée en débit ou si le réseau est coupé,
l'édition est quand même publiée avec des placeholders graphiques. Utilisez
`--no-images` pour ignorer Unsplash volontairement.

## Surcharges d'images locales

Pour rendre un numéro totalement hors ligne, téléchargez vous-même des images
depuis Unsplash (ou utilisez les vôtres) et placez-les à :

```text
assets/cover.jpg
assets/article-01.jpg
assets/article-02.png
```

Le moteur de rendu préfère ces fichiers à Unsplash pour l'emplacement
correspondant. Les extensions prises en charge sont `.jpg`, `.jpeg`, `.png`,
`.webp` et `.avif`.

## Reconstruire l'édition HTML

Relancez `generate html` après avoir modifié le template ou ajouté des
surcharges. Les URLs de photos de `assets/credits.json` sont réutilisées ;
passez `--refresh-images` pour relancer la recherche Unsplash, ou
`--cover-query "..."` pour choisir un autre sujet de couverture. Une
reconstruction n'appelle jamais de LLM.

## Tests

Les tests utilisent des agents factices et ne nécessitent ni LM Studio ni accès
réseau :

```bash
python -m unittest discover -s tests -v
```

Ils couvrent les migrations, le stockage, la consolidation des prompts, les
transactions numéro/article, la suppression en cascade, les tirages aléatoires
du mapper, l'épuisement des formats, le routage interviewer, l'ordre des étapes
par article, la récupération/résumé déterministe de la recherche, le passage
recherche->writer, le pass-through des métadonnées, le comportement du
dry-run, l'ordre linéaire, la concaténation du reducer, le filtrage des
niveaux de log, les transitions de statut, la gestion d'échec, le parsing et
l'échappement des articles HTML, les replis d'images, les surcharges locales,
et le client Unsplash (recherche/cache/attribution).

## Docker

```bash
docker build -t aem-prototype .
docker run --rm -it \
  -v aem-data:/data \
  -e AEM_BASE_URL=http://host.docker.internal:1234/v1 \
  aem-prototype list magazines
```

Le point d'entrée de l'image est `python -m aem` ; `list magazines` est ajouté
comme arguments CLI. Aucun script console n'est installé dans l'image.

Les prompts d'auteurs et de formats sont intégrés à l'image dans
`/app/prompts/authors` et `/app/prompts/formats`. Montez un répertoire
par-dessus pour modifier les catalogues sans reconstruire l'image. Sous Linux,
`host.docker.internal` peut nécessiter
`--add-host=host.docker.internal:host-gateway`.
