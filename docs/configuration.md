# Configuration

[Documentation](README.md) · [Installation](installation.md)

Les exemples génériques `config/*.example.yaml` sont versionnés ; les YAML actifs, `.env`, photos, références CV et `data/` sont privés. Ne pas remplacer un fichier actif lors d'une mise à jour. Les modèles Pydantic valident la configuration. Les chemins ci-dessous sont ceux de Docker Compose fourni.

## Fichiers et responsabilités

| Fichier | Rôle | Modification |
| --- | --- | --- |
| `config/profile.yaml` | Parcours, compétences, aspirations | Onglet Profil ou YAML |
| `config/personal.yaml` | Identité, contacts, photo, loisirs | YAML local |
| `config/searches.yaml` | Métiers et critères de recherche | YAML local |
| `config/sources.yaml` | Sources de collecte | YAML local |
| `config/llm.yaml` | Modèles et réglages par tâche | Onglet Paramètres ou YAML |
| `config/web_features.yaml` | Onglets, éditeur, compteurs, confidentialité visuelle, conservation des documents | YAML puis redémarrage web |
| `.env` | Mot de passe DB, clés API, debug | Fichier local puis recréation des services consommateurs |

## Recherches — `config/searches.yaml`

```yaml
searches:
  - id: marketing_france
    name: Marketing digital - France
    enabled: true
    target_roles: [Digital Marketing Manager, Responsable marketing digital]
    title_aliases: [CRM Manager, Growth Marketing Manager]
    country_codes: [FR]
    remote_policies: [REMOTE, HYBRID, ONSITE]
    include_unknown_remote: true
    contract_types: [CDI, CDD]
    seniority_levels: [MID, SENIOR]
    include_unknown_seniority: true
    minimum_score: 60
```

Les intitulés ciblés et alias pilotent le filtre de collecte. Les autres critères décrivent les modalités acceptées, pas des instructions de suppression. Les listes obligatoires ne doivent pas être vides. `minimum_score` intervient notamment dans les alertes. Le classement par règles et l'analyse LLM constituent deux évaluations différentes. L'import volontaire d'une annonce contourne le filtre d'intitulés.

## Sources — `config/sources.yaml`

```yaml
sources:
  - id: exemple_smartrecruiters
    provider: smartrecruiters
    organization: Entreprise exemple
    board_identifier: TO_BE_CONFIGURED
    country: FR
    enabled: false
    poll_interval_minutes: 120
```

Connecteurs implémentés : `greenhouse`, `lever`, `smartrecruiters`, `talentsoft_rss`, `public_portal`, `safran_public`. Adapter les identifiants avant activation ; vérifier chaque source en lecture seule. La planification globale est contrôlée dans Collectes et enregistrée en base. Voir [Sources et import](sources-et-import.md).

## Profil candidat — `config/profile.yaml`

Le profil est configuré depuis **Profil** dans l'interface. Le fichier YAML est la **seule
source de vérité** : chaque enregistrement ajoute, modifie ou supprime immédiatement une
entrée du fichier. Les informations ne sont pas stockées dans PostgreSQL.

Sections : présentation professionnelle et objectifs, expériences, formations,
projets, langues, compétences, qualités professionnelles et liens (intitulé et URL).
Les dates sont au format `AAAA-MM` (mois/année), et peuvent rester vides lorsque le
mois n’est pas connu ; les formations acceptent aussi une année seule. L’exemple est `config/profile.example.yaml`.

Chaque expérience, formation et projet peut définir `cv_priority` : `required`
(doit apparaître dans le CV), `high`, `medium` (valeur par défaut) ou `low`
(facultatif, retiré en premier si la page déborde). Le réglage est disponible dans
l'éditeur de profil. Les anciennes entrées YAML sans ce champ restent valides.

Chaque expérience accepte aussi un `id` stable, `mandatory`, `include_by_default`,
`experience_type` (`employment` ou `transverse_assignment`) et
`parent_experience`. Une mission transverse peut donc être exclue par défaut sans
coder son nom dans l'application. Les anciennes expériences restent facultatives
pour l'obligation et incluses par défaut.

Dans une expérience, le champ facultatif `cv_highlights` permet d'indiquer jusqu'à
cinq réalisations exactes à préserver, une par ligne dans l'éditeur. Elles doivent
être reprises textuellement dans une puce du CV ; une réduction de page ne les retire
pas. `cv_highlights_en`, facultatif, associe les traductions anglaises par position et
doit donc contenir autant d'éléments que `cv_highlights`. S'il est absent ou vide, les
anciens profils restent valides et le texte source est conservé. Éviter d'y saisir des
coordonnées personnelles.

Les formations acceptent `qualification_en`, `institution_en`,
`field_of_study_en`, `description_en` et `status` (`completed` ou `in_progress`).
Les langues acceptent `name_en`, `level_en`, `description_en`, ainsi que
`certification_name`, `certification_score` et `certification_max_score`. Ces
informations sont assemblées localement dans le CV et restent disponibles au LLM
pour l'analyse de compatibilité.

Les compétences historiques sous forme de chaînes restent valides. Une compétence
peut désormais être un objet avec `id`, `name`, `category`, `level`,
`years_practice` et `evidence`. Un ID stable est généré depuis le nom s'il manque ;
aucun niveau de pratique n'est inféré.

Le service `web` monte `./config` en **lecture/écriture** pour enregistrer le profil.
`app` et `scheduler` conservent un accès en lecture seule. Protéger `profile.yaml` et
ne pas le committer : il contient des informations personnelles.

Il n'y a pas de champ dédié à la mobilité. Pour qu'elle puisse être mentionnée dans un
document, indiquer dans la présentation du profil la région d'attache actuelle et une
ouverture explicite à la mobilité. Les prompts CV/lettre comparent ces éléments à la
localisation de l'offre et ne font pas d'inférence si l'un manque, est ambigu ou si le poste
est à distance. Cette déclaration est retirée du prompt d'analyse sémantique et n'influence
pas le matching. Les anciennes clés `mobility` d'un `personal.yaml` existant sont tolérées
pour compatibilité, mais ignorées.

Les catégories de compétences sont enregistrées dans `candidate.skill_categories`. Les compétences sans catégorie apparaissent dans le groupe Autre. Les anciennes chaînes de compétences et les anciens champs compatibles restent lisibles. Le niveau et les preuves éventuellement présents dans le YAML ne sont pas inventés par l’éditeur.

Pour les anciens profils stockés en base, voir [Récupération historique](exploitation.md#récupération-dun-ancien-profil).

## Modèles et réglages par tâche

Dans **Paramètres**, trois formulaires indépendants sont disponibles :

| Tâche | Clé modèle | Utilisation |
| --- | --- | --- |
| Analyse des offres | `analysis_model` | Analyse individuelle et worker ; comptage du profil |
| Génération et import CV | `cv_model` | Extraction depuis un CV existant et personnalisation |
| Lettres de motivation et messages | `letter_model` | Lettres et messages courts |

Les clés `analysis_parameters`, `cv_parameters` et `letter_parameters` contiennent les réglages de tâche. Les clés `*_num_predict` définissent la limite de sortie et `*_reasoning_effort` l'effort OpenAI. Les valeurs absentes héritent des paramètres partagés `llm` ; l'effort par défaut est `medium` et la limite OpenAI par défaut, sans surcharge, est de 32 768 tokens (bornée au contexte). Les anciennes configurations sont acceptées par le chargeur ; privilégier l'interface pour les enregistrer au format actuel.

| Paramètre | Ollama | Hugging Face | OpenAI |
| --- | --- | --- | --- |
| Modèle | Tag installé | Identifiant `hf:…` | Identifiant `openai:…` |
| Fenêtre de contexte | Réglable selon le catalogue | Valeur du catalogue | Valeur du catalogue |
| Température | Oui | Oui | Non envoyée aux modèles de raisonnement |
| Effort de raisonnement | Non | Non | `low`, `medium`, `high`, `xhigh`, `max` selon le formulaire |
| Limite de sortie | Oui | Oui | Oui, raisonnement compris |
| Maintien en mémoire | Oui | Non | Non |
| Délai maximal | Oui | Oui | Oui |

La liste des limites de sortie propose 8 192, 16 384, 32 768 et 65 536 tokens lorsque le contexte le permet, avec des valeurs adaptées aux petits contextes et conservation des anciennes valeurs valides. Une limite élevée n'oblige pas le modèle à générer autant de tokens. Le budget d'entrée et de sortie doit rester compatible avec la fenêtre disponible. Le nombre d'analyses simultanées (1 ou 2) est spécifique à l'analyse des offres ; ce n'est pas une limite globale des générations documentaires.

Le catalogue effectif, ses plafonds et ses identifiants sont dans [`semantic/settings.py`](../src/job_assistant/semantic/settings.py). Ce catalogue décrit le code livré, non une garantie de disponibilité commerciale des modèles. Les modifications enregistrées dans Paramètres sont relues pour les nouvelles opérations. Elles ne déclenchent pas une réanalyse générale des offres.

### Ollama (local)

Le modèle doit être installé sur l'hôte. Le serveur est accessible depuis Docker via `OLLAMA_BASE_URL` ; seuls les modèles installés du catalogue sont sélectionnables. Le YAML `model_windows` définit les paliers autorisés, validés côté serveur. Une fenêtre plus grande augmente la consommation de mémoire. Le compteur exact utilise Ollama et n'est disponible que lorsque le tokenizer répond.

### Hugging Face (distant)

Créer un jeton autorisant les appels aux Inference Providers et définir `HF_TOKEN` dans `.env`. Le web et le worker doivent être recréés pour recevoir le jeton. L'application utilise les modèles du catalogue ; selon le fournisseur, une requête structurée refusée peut être retentée en JSON libre avec le schéma dans le prompt. Les résultats restent validés. La fenêtre du catalogue est informative, sans réglage de mémoire locale. Des crédits et des autorisations peuvent être nécessaires ; consulter les conditions du compte et du fournisseur. Le compteur d'entrée local est indisponible.

### OpenAI (distant)

Définir `OPENAI_API_KEY` dans `.env`, puis recréer les services consommateurs :

```powershell
docker compose --profile llm up -d --force-recreate web llm-worker
```

Sélectionner un modèle pris en charge dans les trois formulaires. L'implémentation utilise la Responses API avec sortie structurée et `store=False`. Cette option ne garantit pas l'absence de toute rétention par le fournisseur. Les refus et réponses incomplètes sont traités comme des erreurs. Le raisonnement fait partie de la limite de sortie. Les métriques retournées peuvent inclure entrée, cache, sortie et raisonnement. Les coûts affichés sont des estimations issues du catalogue tarifaire du code (`semantic/pricing.py`), pas des factures ni des tarifs garantis. Le compteur prévisionnel exact n'est pas disponible pour les modèles distants.

### Confidentialité des appels

Ne pas confondre exécution locale de l'application et exécution locale du modèle. En mode distant, l'offre et le contexte professionnel nécessaire quittent la machine. Le code filtre les coordonnées et données personnelles détectées, notamment à partir de `personal.yaml`, et contrôle les sorties. Configurer `personal.yaml` avant un import CV distant : il est requis pour filtrer le nom. Le filtrage n'est pas une anonymisation exhaustive de toute information professionnelle ou sensible ; vérifier le texte libre et choisir Ollama si l'envoi à un fournisseur est indésirable. Les clés API restent dans `.env`, pas dans le profil ou dans les prompts.

## Options de l'interface

Créer `config/web_features.yaml` depuis son exemple si nécessaire, sans écraser un fichier existant :

```yaml
tabs:
  dashboard: true
  profile: true
  jobs: true
  duplicates: true
  ranking: true
  notifications: true
  runs: true
  settings: true
prompt_editor: true
token_counter: true
llm_metadata: true
document_storage: false
cv_attribution: false
```

| Option | Effet |
| --- | --- |
| `tabs.*` | Masque l'onglet et bloque les routes web correspondantes ; ne désactive pas les services métier internes |
| `prompt_editor` | Active l'édition des prompts ; désactiver ne réinitialise pas les prompts personnalisés déjà utilisés |
| `token_counter` | Active les compteurs d'entrée compatibles Ollama ; indépendant des métriques après génération |
| `llm_metadata` | Affiche modèles, réglages techniques, coûts, statistiques et diagnostics dans les pages concernées |
| `document_storage` | Active la conservation privée des derniers documents par annonce, type et langue |
| `cv_attribution` | Propose la mention Job Assistant facultative dans l’aperçu du CV |

Toutes ces options sont indépendantes ; elles valent `true` par défaut, sauf `document_storage` et `cv_attribution`. Avec `llm_metadata: false`, la page Paramètres reste accessible et les métadonnées peuvent demeurer dans les réponses et le stockage : c'est un masquage visuel, pas un contrôle d'accès. Avec `token_counter: true`, les compteurs d’entrée restent visibles si compatibles ; les désactiver également pour des captures sans statistiques techniques. Si le tableau de bord est masqué, l'accueil redirige vers les annonces ou le premier onglet actif. Redémarrer `docker compose restart web` après modification.

Voir [Documents de candidature](documents-candidature.md) pour le stockage et [Analyse IA](analyse-pipeline-v3.md) pour les prompts.

## Variables d'environnement

| Variable | Rôle |
| --- | --- |
| `POSTGRES_PASSWORD`, `DATABASE_URL` | Mot de passe local et URL SQLAlchemy injectée par Compose |
| `SEARCH_CONFIG_PATH`, `SOURCES_CONFIG_PATH`, `PROFILE_CONFIG_PATH` | Chemins des YAML métier |
| `LLM_CONFIG_PATH`, `PERSONAL_CONFIG_PATH`, `WEB_FEATURES_PATH` | Chemins de configuration LLM, personnelle et web |
| `OLLAMA_BASE_URL` | Adresse du serveur Ollama |
| `HF_TOKEN`, `OPENAI_API_KEY` | Identifiants secrets des fournisseurs distants |
| `LLM_DEBUG` | `0` par défaut ; `1` active des traces détaillées, à réserver au diagnostic local |
| `CV_COMPILER_MODE`, `CV_JOBS_DIR` | Mode de compilation et dossier d'échange avec le compilateur |
| `CV_ALLOW_LOCAL_COMPILE` | Opt-in de compilation locale, moins isolée |
| `APPLICATION_DOCUMENTS_DIR` | Répertoire privé de stockage ; `/data/application-documents` dans Compose |

Les variables effectivement transmises sont décrites dans [`compose.yaml`](../compose.yaml). Les fichiers montés dans `config/` sont modifiables depuis le web uniquement ; les autres services utilisent un montage en lecture seule. Ne pas rendre accessibles publiquement `.env`, les traces, `config/` ou `data/`.
