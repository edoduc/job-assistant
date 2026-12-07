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

## Profil candidat — `config/profile.yaml`

Le profil est configuré depuis **Profil** dans l'interface. Le fichier YAML est la **seule
source de vérité** : chaque enregistrement ajoute, modifie ou supprime immédiatement une
entrée du fichier. Les informations ne sont pas stockées dans PostgreSQL.

Sections : présentation professionnelle et objectifs, expériences, formations,
projets, langues (nom, niveau, description), compétences, qualités professionnelles,
liens (intitulé et URL). Les dates sont au format `AAAA-MM` (mois/année), et peuvent
rester vides lorsque le mois n'est pas connu. L'exemple est
`config/profile.example.yaml`.

Le service `web` monte `./config` en **lecture/écriture** pour enregistrer le profil.
`app` et `scheduler` conservent un accès en lecture seule. Protéger `profile.yaml` et
ne pas le committer : il contient des informations personnelles.

### Import depuis la v1

Dans la v1, le profil le plus récent pouvait être enregistré dans PostgreSQL. **Avant
la première édition de la v1.1**, exporter explicitement cette version :

```powershell
docker compose run --rm app python -m job_assistant.persistence.export_legacy_profile --output /data/profile-from-db.yaml
Copy-Item config/profile.yaml config/profile.v1.backup.yaml
Copy-Item data/profile-from-db.yaml config/profile.yaml
```

**Examiner le YAML exporté avant les deux `Copy-Item`** : le fichier existant peut
contenir des modifications personnelles plus récentes. L'export refuse d'écraser
un fichier de destination existant. Pour refaire l'export, choisir un autre nom.
La base conserve ses anciennes tables pour une éventuelle récupération, sans les
utiliser pour les nouveaux profils.

## Variables d’environnement

| Variable | Rôle |
| --- | --- |
| `POSTGRES_PASSWORD` | Mot de passe PostgreSQL utilisé par Compose, défini dans `.env` |
| `DATABASE_URL` | URL SQLAlchemy vers PostgreSQL, injectée par Compose |
| `SEARCH_CONFIG_PATH` | Chemin du YAML des recherches |
| `SOURCES_CONFIG_PATH` | Chemin du YAML des sources |
| `PROFILE_CONFIG_PATH` | Fichier YAML actif du profil |
| `LLM_CONFIG_PATH` | Fichier YAML des paramètres Ollama (`config/llm.yaml`) |
| `OLLAMA_BASE_URL` | Serveur Ollama sur Windows, accessible au web et au worker Docker |
| `HF_TOKEN` | Jeton Hugging Face (facultatif), pour les modèles en ligne ; défini dans `.env`, transmis au web et au worker |
| `PERSONAL_CONFIG_PATH` | Données personnelles du CV (`config/personal.yaml`), jamais envoyées au LLM — voir [Génération du CV](generation-cv.md) |
| `CV_COMPILER_MODE` | `service` (conteneur `latex-compiler`, recommandé) ou `local` (avec `CV_ALLOW_LOCAL_COMPILE=1`) |
| `CV_JOBS_DIR` | Dossier d'échange avec le service de compilation (`/jobs` dans Compose) |

Les paramètres exacts injectés à chaque service sont visibles dans `compose.yaml`. Ne pas committer `.env`, les CV ou le profil personnel.

## Paramètres Ollama

Le modèle et sa fenêtre de contexte sont définis par le fichier YAML, et non
plus par les anciennes variables d’environnement. Dans l'interface **Paramètres**, deux profils indépendants
sont configurables : **Analyse des annonces** et **CV et lettres de motivation**.
Les réglages sont enregistrés dans `config/llm.yaml` (modèle, fenêtre de
contexte, température, longueur de réponse, durée de conservation, délai et
concurrence). Un exemple est fourni dans `config/llm.example.yaml`.

Trois modèles sont proposés : `llama3.2:1b`, `qwen2.5:3b` et `mistral:7b`.
Seuls les modèles déjà installés dans Ollama sont sélectionnables. Le catalogue
`model_windows` du YAML définit les paliers de fenêtre proposés dans le
curseur ; les limites sont également vérifiées côté serveur.

Chaque clic sur **Analyser** crée une nouvelle analyse. La dernière analyse
réussie reste visible pendant la nouvelle tentative et si celle-ci échoue.
Les modifications de paramètres sont prises en compte pour les prochaines
analyses, sans nécessiter de reconstruire les conteneurs (volume de
configuration partagé avec le worker).

Le nombre de tokens du profil est calculé sur le profil **déjà enregistré**,
après ouverture/retour à la page Profil, et non pendant la saisie.

La concurrence configurée pour l’analyse contrôle le nombre maximal de
requêtes simultanées du worker d’annonces. L’import CV est lancé depuis
l’interface web et n’est pas compris dans cette limite.


### Modèles en ligne (Hugging Face)

La liste **Modèle LLM** est groupée par fournisseur : **Ollama — local** et
**Hugging Face — en ligne**. Le modèle choisi détermine la méthode : un modèle dont
l'identifiant commence par `hf:` (par exemple `hf:meta-llama/Llama-3.3-70B-Instruct`)
passe par l'API *Inference Providers* de Hugging Face, les autres par Ollama. Les
deux méthodes coexistent et se changent depuis Paramètres, sans reconstruire.

Prérequis :

1. créer sur Hugging Face un jeton avec la permission « Make calls to Inference
   Providers » ;
2. l'ajouter dans `.env` : `HF_TOKEN=hf_...` ;
3. recréer les conteneurs `web` et `llm-worker` pour qu'ils lisent la variable.

Sans `HF_TOKEN`, les modèles en ligne sont affichés mais désactivés. Ollama peut
être arrêté : un modèle en ligne reste enregistrable.

Points d'attention :

- **Coût** : les appels sont facturés sur les crédits du compte Hugging Face. Un compte
  gratuit n'inclut pas de crédits ; il faut un abonnement PRO (crédits mensuels
  inclus) ou des crédits achetés. Une analyse (un seul appel, réponse longue) coûte de
  l'ordre d'une fraction de centime à quelques centimes selon le modèle.
  Crédits épuisés : l'analyse échoue avec le message « Crédits Hugging Face épuisés ».
- **Confidentialité** : l'offre et le profil sont envoyés à Hugging Face et au
  fournisseur d'inférence qui sert le modèle. À ne pas utiliser si le profil contient
  des données sensibles.
- **Réglages ignorés** : la fenêtre de contexte et la durée de conservation en mémoire
  ne sont pas envoyées au service. La température et la réponse maximale le sont.
- **Compteur de tokens** : indisponible, Hugging Face n'expose pas le tokenizer des
  modèles ; aucune estimation n'est affichée.
- **Sortie structurée** : la réponse est demandée selon le schéma JSON ; si le
  fournisseur le refuse, l'application réessaie en mode JSON libre avec le schéma dans
  le prompt. La réponse reste validée comme pour Ollama.

Modèles proposés (catalogue dans `semantic/settings.py`) : Qwen3 235B A22B Instruct,
Llama 3.3 70B Instruct, Gemma 3 27B, DeepSeek V3.2, gpt-oss 120B et Qwen 2.5 72B
Instruct. gpt-oss est un modèle de raisonnement : ses tokens de réflexion comptent dans
la réponse maximale.

### Modèle LLM unique

L’onglet **Paramètres** définit un seul modèle LLM et un seul ensemble de réglages
pour l'analyse de CV, l'analyse d'annonces et la génération future de CV ou lettres.
Le fichier `config/llm.yaml` est créé ou mis à jour lors de l’enregistrement.
Les fenêtres de contexte autorisées selon le modèle sont définies dans
`model_windows` (voir `config/llm.example.yaml`).

Un ancien `llm.yaml` avec les sections `analysis`, `cv_analysis`, `generation`
ou `documents` est accepté. La configuration `analysis` est prioritaire lors de
la conversion ; à défaut, l'application utilise `cv_analysis`, puis
`generation`, puis `documents`. Le fichier n'est réécrit qu'à l'enregistrement.

### Analyse des annonces

Une annonce est analysée en un seul appel : le modèle joue le rôle d'un conseiller
et renvoie un JSON en puces courtes (missions, compatibilité technique, compatibilité
avec les envies, informations diverses, conclusion) ainsi que la ville, l'expérience,
le contrat et le télétravail de l'offre. L'ancienne méthode en trois étapes et le
réglage `analysis_mode` ont été supprimés ; la clé encore présente dans un `llm.yaml`
est ignorée et disparaît à la prochaine sauvegarde. Régler la **réponse maximale** sur
2048 tokens ou plus (davantage pour un modèle de raisonnement) et, pour un modèle
Ollama, la **fenêtre de contexte** sur 16 384 tokens ou plus (tout le profil est
envoyé). Le bouton **Prompt** d'une fiche affiche les deux prompts de l'appel avec
une mise en forme Markdown et permet de les modifier. Voir `analyse-pipeline-v3.md`.

Le bas de la page Profil affiche discrètement le modèle LLM, la fenêtre configurée
et le nombre de tokens du profil enregistré. Le comptage ne dépend pas des
modifications non enregistrées.
