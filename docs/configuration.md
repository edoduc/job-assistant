# Configuration

Les paramètres de recherche et de source sont des fichiers YAML montés dans les conteneurs depuis `config/`. Ne pas modifier les configurations personnelles pour satisfaire un test : les tests métier disposent de leurs propres profils de référence.

## Recherches — `config/searches.yaml`

```yaml
searches:
  - id: ai_junior_france
    name: "Métiers IA - France"
    enabled: true
    target_roles: ["AI Engineer", "Data Scientist", "Machine Learning Engineer"]
    title_aliases: ["MLOps Engineer", "Computer Vision Engineer"]
    country_codes: [FR]
    remote_policies: [REMOTE, HYBRID]
    include_unknown_remote: true
    contract_types: [CDI, CDD]
    seniority_levels: [JUNIOR]
    include_unknown_seniority: true
    minimum_score: 60
```

Les listes de modalités et de séniorité décrivent ce qui est accepté, et non des instructions sur les données à supprimer. Pour autoriser temporairement d’autres valeurs, les ajouter aux listes ; ne pas vider des listes obligatoires. Le seuil `minimum_score` contrôle notamment les alertes. Les années minimales explicitement requises jusqu’à **2 ans inclus** sont classées `JUNIOR` ; de 3 à 4 ans `MID`, puis 5 ans et plus `SENIOR` (sous réserve d’indices explicites contraires dans le titre). Un écart d’expérience peut conduire à `REVIEW`, pas nécessairement à l’exclusion.

## Sources — `config/sources.yaml`

```yaml
sources:
  - id: alten
    provider: smartrecruiters
    organization: ALTEN
    board_identifier: ALTEN
    country: FR
    enabled: true
    poll_interval_minutes: 120
```

Types de fournisseurs implémentés : `greenhouse`, `lever`, `smartrecruiters`, `talentsoft_rss`, `public_portal`, `safran_public`. **Implémenté ne signifie pas nécessairement opérationnel** : vérifier chaque portail en lecture seule avant l’activation automatique. Pour SmartRecruiters, le code pays envoyé à l’API est normalisé en minuscules.

Des fichiers `config/sources.*.example.yaml` fournissent des configurations d’exemple. Copier individuellement les blocs voulus dans le fichier actif, plutôt que remplacer la liste des sources existantes. Une source désactivée (`enabled: false`) n’est pas collectée. Le statut de l’automatisation globale se règle dans l’interface et est stocké en base.

## Profil initial — `config/profile.yaml`

Le profil YAML est une solution de départ : il peut renseigner le titre, les compétences, les expériences, les projets, les formations et `years_experience`. Un exemple sans données personnelles se trouve dans `config/profile.example.yaml`. Le profil maître édité dans le web est versionné en PostgreSQL et prend priorité après son premier enregistrement.

## Variables d’environnement

| Variable | Rôle |
| --- | --- |
| `POSTGRES_PASSWORD` | Mot de passe PostgreSQL utilisé par Compose, défini dans `.env` |
| `DATABASE_URL` | URL SQLAlchemy vers PostgreSQL, injectée par Compose |
| `SEARCH_CONFIG_PATH` | Chemin du YAML des recherches |
| `SOURCES_CONFIG_PATH` | Chemin du YAML des sources |
| `PROFILE_CONFIG_PATH` | Chemin du profil YAML de repli |
| `CV_STORAGE_DIR` | Emplacement persistant des fichiers CV |
| `OLLAMA_MODEL` | Modèle Ollama pour l’analyse locale, par défaut `qwen2.5:3b` |
| `OLLAMA_BASE_URL` | Serveur Ollama, généralement `http://host.docker.internal:11434` dans Docker |

Les paramètres exacts injectés à chaque service sont visibles dans `compose.yaml`. Ne pas committer `.env`, les CV ou le profil personnel.
