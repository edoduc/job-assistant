# Architecture technique

Job Assistant sépare le web, les collectes, les traitements LLM et la persistance. Les services Python utilisent le même package `job_assistant` et la même base PostgreSQL.

```text
Navigateur (127.0.0.1:8000)
         │
         ▼
FastAPI / Jinja2 ─────────► PostgreSQL (offres, tâches, alertes, favoris et analyses)
         │                        ▲
         ├── demande collecte ────┤◄── Scheduler (collectes et notifications)
         └── demande analyse ─────┤◄── LLM worker ──► Ollama sur Windows
                                  ▲
                    Commandes CLI ─┘

Documents CV : data/profile-documents/ (dossier persistant sur l’hôte)
```

## Modules source

| Package / fichier | Responsabilité | Technologies |
| --- | --- | --- |
| `domain/` et `core/config.py` | Contrats métier, validation des paramètres | Pydantic, YAML |
| `connectors/` | Clients des plateformes et flux | httpx, XML / HTML |
| `ingestion/` | Normalisation, extraction, filtre métier, import d’URL, détection de doublons | Python, règles et expressions régulières |
| `matching.py` | Score déterministe et explications | Python |
| `persistence/` | ORM, événements, profils, alertes et tâches | SQLAlchemy, PostgreSQL |
| `migrations/` | Évolution du schéma | Alembic |
| `automation/scheduler.py` | Collectes programmées, file des demandes et protection de concurrence | Python, PostgreSQL |
| `web/app.py`, `web/profile_routes.py` | API et pages locales | FastAPI, Jinja2, CSS/JavaScript |
| `profile_cv.py` | Lecture et proposition de données de CV | pypdf, python-docx |
| `semantic/ollama.py` | Prompts, validation des preuves et analyse hybride | httpx, Pydantic, Ollama |
| `semantic/worker.py` | Traitement asynchrone des analyses | Python, PostgreSQL |
| `cli.py` | Administration, collecte et consultation en terminal | argparse |

## Parcours d’une annonce

1. Le connecteur conserve le snapshot source disponible (`api-json`, entrée RSS XML, HTML ou brut indisponible) ; le normaliseur en déduit séparément un `JobOffer` canonique.
2. Le filtre d’intitulé décide si la collecte peut enregistrer l’offre. L’import volontaire contourne **uniquement ce filtre de stockage**.
3. Le dépôt SQL conserve séparément le snapshot source, le payload canonique, la provenance des six champs métier, les corrections manuelles, les identifiants externes, événements et historique.
4. Le moteur de règles calcule la compatibilité et le score en tenant compte des recherches et du profil.
5. Le worker Ollama (facultatif) produit un résultat sémantique validé par extraits littéraux ; le score reste borné par les règles objectives.
6. Les notifications sont créées pour les offres nouvelles qui satisfont les critères d’alerte.

## Persistance

Les migrations `0001` à `0011` définissent le schéma courant : offres, exécutions de collecte, événements, notifications, pilotage des collectes, anciennes données de suivi, versions du profil, documents CV, analyses LLM, prompts, snapshots source, provenance des métadonnées et statut de candidature. Les snapshots sont nullable pour les offres historiques et les connecteurs sans réponse brute individualisée ; les flux partagés sont stockés une seule fois et référencés par les annonces. Le volume nommé Compose `postgres_data` contient PostgreSQL ; `./data` contient notamment les fichiers CV. **La sauvegarde de la base seule ne sauvegarde pas les fichiers CV.**

## Contraintes de sécurité et de qualité

L’interface est liée à la boucle locale et n’a pas d’authentification multi-utilisateur. Les formulaires utilisent une protection CSRF et les imports sont limités aux URL publiques autorisées par les vérifications du code. Les flux partiels ne sont pas une preuve de fermeture des offres. Les textes des offres et profils sont traités comme des données non fiables pour le LLM ; les compétences sans preuve sont classées à vérifier.

L'ouverture à la mobilité peut être indiquée explicitement dans la présentation du profil.
Les prompts CV/lettre la comparent à la localisation de l'offre et ne la mentionnent que
si le poste est clairement hors de la région d'attache déclarée. Cette phrase est filtrée
du prompt d'analyse sémantique ; elle n'influence donc pas le matching ou le classement.
Les anciennes clés `mobility` de `personal.yaml` restent acceptées pour compatibilité,
mais ne sont plus utilisées.

## Profil YAML et import CV ponctuel

`persistence/profile_store.py` lit exclusivement `config/profile.yaml` : écriture
atomique via `os.replace` et validation Pydantic/YAML. Le montage Docker du dossier
`config` est accessible en écriture uniquement au conteneur web.

`web/profile_routes.py` propose l'édition des sections, la mesure des tokens et
l'import de CV. `profile_cv.py` extrait localement le texte PDF/DOCX ;
`semantic/cv_import.py` appelle Ollama et vérifie que chaque proposition correspond
à un extrait présent dans le document. Aucune copie durable du fichier n'est
conservée. Les propositions restent uniquement dans la réponse du navigateur
jusqu'à leur validation.

`semantic/ollama.py` construit l'unique représentation textuelle du profil utilisée
pour les preuves et les prompts. `semantic/profile_tokens.py` mesure ce même texte
via `/api/generate` en mode `raw`, récupère la capacité maximale du modèle via
`/api/show` et indique séparément la fenêtre effectivement configurée.

Les anciennes tables de versions du profil et de CV restent présentes pour permettre
l'export sécurisé des profils v1. Elles ne sont plus utilisées par la gestion
courante du profil. L'outil `persistence/export_legacy_profile.py` assure l'export
manuel vers un fichier YAML distinct. Le profil courant peut définir des IDs
stables, expériences obligatoires ou transverses, formations bilingues, statut
de formation, langues/certifications et compétences structurées. Ces faits fixes
ne sont pas générés par le LLM CV.

## Enrichissement et rejet des annonces

Les migrations `0007` à `0011` étendent la découverte, les prompts, les snapshots
bruts, la provenance des métadonnées et la déduplication des snapshots partagés.
Une analyse asynchrone peut compléter ou invalider
une extraction uniquement avec une preuve exacte ; les valeurs source et
corrections manuelles gardent la priorité. Les valeurs inconnues restent
distinctes des valeurs négatives. Les deux scores sont lus dans le dernier
résultat sémantique réussi. La requête `/jobs` n'appelle pas de LLM.

Le statut `REJECTED` n'efface pas la ligne : l'identité source/externe reste
enregistrée pour dédupliquer les collectes. `repository.save_collection` refuse
de réactiver les offres rejetées. La restauration exige une action web explicite.
