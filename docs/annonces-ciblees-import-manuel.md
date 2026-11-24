# Catalogue ciblé et import d'annonces par URL (pré-LOT 6.3)

## Stockage des collectes

Les collectes CLI `collect --save`, planifiées et déclenchées par le web
n'insèrent en PostgreSQL que les annonces dont **le titre** correspond aux
`target_roles` ou `title_aliases` d'au moins une recherche **active** de
`config/searches.yaml`. Les contraintes contrat / télétravail / séniorité ne
sont **pas** des motifs d'exclusion du stockage : elles servent au classement.
La collecte brute et les compteurs de sources restent inchangés.

Le changement est rétrocompatible au niveau du schéma PostgreSQL : aucune
migration n'est nécessaire. Les annonces hors cible **déjà présentes** ne sont
pas supprimées automatiquement. Le nettoyage est explicitement opt-in.

## Nettoyage historique optionnel

1. Faire une sauvegarde : `./scripts/backup-db.ps1` depuis PowerShell.
2. Aperçu seulement, sans suppression :
   `docker compose run --rm app job-assistant jobs prune-off-target`
3. Examiner les titres listés et la configuration des recherches actives.
4. Suppression volontaire :
   `docker compose run --rm app job-assistant jobs prune-off-target --apply`

**Attention :** `--apply` supprime les lignes hors cible, les suivis manuels,
notifications et événements qui leur sont liés. Les compteurs agrégés des runs
restent conservés. Les offres `source_id=manual` sont toujours protégées.
Une recherche désactivée n'est pas prise en compte dans le calcul.

## Ajout volontaire par URL

Dans **Annonces**, coller une URL HTTPS publique et cliquer **Lire et ajouter**.
Le serveur tente de lire les métadonnées et `JobPosting` JSON-LD ; si la fiche
est suffisante, l'offre est insérée avec `source_id=manual`, même si son titre
ne correspond à aucun métier cible. Un import identique ne crée pas de doublon.
L'URL originale reste visible dans la fiche. Une page protégée (403), chargée
uniquement en JavaScript ou insuffisamment structurée peut refuser l'import.
Aucune protection anti-bot n'est contournée. Le serveur refuse les adresses
privées et les redirections, n'accepte que HTTPS et limite la taille de réponse.
La lecture des URL externes reste destinée à un usage local de confiance ;
un filtrage réseau sortant strict serait nécessaire en cas d'exposition publique.

## Fiche synthétique

- **Missions** : quatre extraits courts, identifiés dans le descriptif source.
- **Compatibilité et score** : règles existantes du LOT 4, sur le profil actuel.
- **Compétences citées** : correspondances textuelles avec ton profil.
- **Technologies non renseignées** : indices issus d'un lexique limité, non une
  preuve d'absence de compétence.
- **Écarts** : contraintes et incertitudes identifiées par le moteur.

Il n'y a **pas encore de résumé LLM ni d'analyse sémantique**. Cette version
prépare l'interface et conserve la description brute en JSON pour la future
analyse par Ollama, sans la réafficher intégralement.

## Validation

```powershell
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
docker compose build app web scheduler
docker compose --profile automation up -d --no-deps --force-recreate web scheduler
```

Tester d'abord une collecte `collect --source naval_group --diagnostics`
(sans `--save`), puis une collecte via l'interface pour vérifier la sélection
au moment de la persistance. Les offres exclues restent visibles dans les
compteurs de collecte, mais ne sont pas ajoutées au catalogue PostgreSQL.
