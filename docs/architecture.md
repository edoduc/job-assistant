# Architecture technique

[Documentation](README.md) · [Développement](developpement.md)

Job Assistant est une application locale mono-utilisateur. Les services Python partagent le package `job_assistant`, une base PostgreSQL et les configurations YAML de l'hôte. Le navigateur n'appelle pas directement les fournisseurs LLM.

## Services et flux

```mermaid
flowchart TD
    Browser[Navigateur local] --> Web[FastAPI / Jinja2 / JS]
    Web --> DB[(PostgreSQL)]
    Scheduler[Scheduler] --> DB
    Scheduler --> Sources[Sources de recrutement]
    Worker[LLM worker] --> DB
    Worker --> Providers[Ollama ou API distante]
    Web --> Providers
    Web --> Files[Config YAML et stockage documentaire optionnel]
    Web --> Jobs[Dossier privé cv-jobs]
    Jobs <--> Compiler[Compilateur LaTeX isolé sans réseau]
    CLI[CLI app] --> DB
    CLI --> Sources
```

- `web` sert l'interface, déclenche les analyses asynchrones, traite les imports de CV et les générations de documents.
- `scheduler` traite les demandes de collecte et la planification, puis génère les alertes métier.
- `llm-worker` traite les analyses d'annonces enregistrées en base, avec les paramètres propres à l'analyse.
- `latex-compiler` reçoit les fichiers nécessaires via un dossier d'échange, sans accès réseau, ni base, ni clés API.
- `app` sert aux commandes ponctuelles (administration, migrations, collectes CLI).

## Modules

| Module | Responsabilité |
| --- | --- |
| `domain/`, `core/config.py` | Modèles métier et validation YAML/Pydantic |
| `connectors/` | Connecteurs ATS, RSS et portails |
| `ingestion/` | Normalisation, extraction, import d'URL, filtrage des intitulés, doublons |
| `matching.py` | Classement déterministe et explications |
| `persistence/` | Dépôts SQLAlchemy, tâches, événements, notifications, stockage du profil YAML |
| `automation/scheduler.py` | Collectes manuelles et programmées |
| `semantic/` | Prompts, clients LLM, réglages par tâche, validation, analyse, worker, import CV |
| `cv/` | Sélection éditoriale, références de profil, confidentialité, rendu LaTeX, compilation et compaction |
| `cover_letter/` | Génération et validation des lettres/messages, rendu et compilation des lettres |
| `web/` | FastAPI, routes, HTML, CSS, JS, options d'interface, aperçus et documents conservés |
| `profile_cv.py` | Lecture ponctuelle PDF/DOCX |
| `cli.py`, `migrations/` | CLI et évolution Alembic du schéma |

## Parcours des données

1. La collecte récupère une source, préserve le snapshot brut disponible et normalise chaque offre. Le filtre d'intitulé contrôle l'enregistrement automatique ; l'import volontaire contourne ce filtre.
2. Le dépôt SQL sépare identité de l'offre, payload canonique, snapshot source, provenance des champs métier, corrections, événements et analyses. Les snapshots communs peuvent être partagés entre plusieurs offres.
3. Le classement déterministe évalue la compatibilité avec une recherche. L'analyse sémantique fournit séparément deux scores et une recommandation. Les propositions d'enrichissement des métadonnées sont contrôlées par le code ; les corrections manuelles gardent la priorité. La liste lit les résultats existants, sans appel LLM par ligne.
4. La génération de CV et de lettres exploite le contexte professionnel filtré, demande une sortie structurée, valide son contenu puis rend localement le document avec les données personnelles nécessaires. Le message court est assemblé sous forme de texte, sans compilation.
5. Le PDF est contrôlé et présenté par un aperçu en mémoire à URL temporaire. Si `document_storage` est actif, la dernière version conforme est enregistrée localement. Le statut de candidature est une action manuelle distincte des générations.

## Persistance

| Données | Emplacement | Durée |
| --- | --- | --- |
| Offres, snapshots, analyses, prompts d'analyse, suivis, collectes, notifications | PostgreSQL, volume `postgres_data` | Durable |
| Profil professionnel, réglages, sources, données personnelles | `config/` sur l'hôte | Durable |
| Derniers documents conformes et messages (opt-in) | `data/application-documents/` | Durable jusqu'au remplacement ou à la suppression |
| Échanges de compilation | `data/cv-jobs/` | Temporaires |
| Aperçus PDF | Mémoire du web (16 maximum, 1 h maximum) | Temporaires |
| Personnalisation des prompts documentaires | `sessionStorage` par annonce et onglet | Session du navigateur |
| CV importé pour extraire le profil | Traitement ponctuel | Pas de conservation durable du document source |

Révision Alembic de référence : `0011` (statut de candidature). Les anciennes tables de profil et de documents importés subsistent pour compatibilité historique ; le profil courant n'y est pas enregistré. Les données documentaires conservées n'ajoutent pas de schéma SQL. Le stockage local utilise une identité dérivée de l'annonce et un fichier par type/langue ; sauvegarder la base et le dossier documentaire ensemble. Voir [Documents](documents-candidature.md) et [Exploitation](exploitation.md).

Le rejet conserve l'identité, les analyses et les documents et empêche la réactivation automatique par une collecte. La suppression définitive web retire les données SQL associées puis tente le nettoyage des documents locaux (une erreur de nettoyage peut laisser des fichiers orphelins) ; les snapshots partagés encore utilisés restent conservés. Une future collecte peut réimporter une annonce effacée.

## Confidentialité et sécurité

- L'interface est exposée sur la boucle locale par Compose, avec protection CSRF des actions. Elle ne constitue pas un service multi-utilisateur authentifié. Ne pas l'exposer sur Internet.
- Les importations d'URL sont soumises aux contrôles de destinations publiques. Les données source sont traitées comme des entrées non fiables et non comme des instructions LLM.
- Les coordonnées, photo et loisirs issus de `personal.yaml` sont utilisés localement pour le rendu. Le filtrage des prompts et le contrôle des réponses réduisent l'exposition de données personnelles ; ils ne garantissent pas l'anonymat de tout le contexte professionnel. En mode distant, ce contexte est envoyé au fournisseur. Les appels OpenAI utilisent `store=False`, sans garantie générale de non-rétention.
- L'ouverture à la mobilité renseignée dans la présentation du profil peut être utilisée pour rédiger les documents ; la déclaration est filtrée du prompt d'analyse et ne sert pas au scoring. Les anciennes clés personnelles de mobilité ne sont plus exploitées.
- Le compilateur est non-root, sans réseau, sans secret, avec système de fichiers en lecture seule, dossier d'échange limité et shell escape désactivé. L'édition LaTeX n'est pas pour autant une autorisation d'exécuter des documents non fiables.
- Les fichiers stockés ne sont pas chiffrés. `llm_metadata` masque visuellement les informations techniques, sans retirer nécessairement les données des réponses HTTP, de la base ni des fichiers. Les traces de debug restent sensibles.
- Les images applicatives copient uniquement les exemples de configuration, le profil générique, le code et les tests ; les données actives sont montées au démarrage. Voir [Exploitation](exploitation.md) pour les anciennes images.

## Contrats et limites

Les modèles Pydantic et schémas de sortie contrôlent les structures et certaines règles de provenance ; ils ne garantissent pas la justesse de toutes les évaluations IA. Les versions et empreintes des prompts/schémas permettent de tracer les résultats. Les scores LLM ne sont pas des probabilités d'embauche. Le pipeline d'analyse est décrit dans [Analyse IA](analyse-pipeline-v3.md), les pipelines documentaires dans [CV](generation-cv.md) et [Lettres](generation-lettres.md).
