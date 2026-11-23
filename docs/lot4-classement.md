# LOT 4 — Classement explicable et suivi manuel (v0.5.0)

## Fonctionnement

Le LOT 4 classe **les offres `OPEN` stockées en PostgreSQL**, sans relancer Greenhouse ni Lever. Le score est un **indice heuristique déterministe**, **pas une probabilité d'obtenir le poste**, ni une mesure de maîtrise des compétences.

| Critère | Points maximum | Calcul |
|---|---:|---|
| Intitulé recherché | 30 | Alias exact normalisé dans le titre |
| Compétences du candidat citées dans l'annonce | 40 | `round(40 × compétences citées / compétences renseignées)` |
| Contrat autorisé | 10 | CDI/CDD, etc. selon la recherche |
| Télétravail autorisé | 10 | Remote/hybride selon la recherche |
| Séniorité autorisée | 10 | Junior, etc. selon la recherche |

Les compétences du candidat sont dédupliquées depuis `candidate.skills`, les technologies des expériences et celles des projets. La reconnaissance est **textuelle**, ignore la casse et les accents, et respecte les limites des mots. Elle ne reconnaît pas encore les synonymes ou les négations contextuelles. Les compétences « non détectées » ne sont pas nécessairement exigées par l'employeur. Une description ne citant pas une compétence ne démontre pas qu'elle n'est pas pertinente.

Une information `UNKNOWN` ne reçoit pas de points pour sa catégorie. La compatibilité (`COMPATIBLE`, `REVIEW`, `INCOMPATIBLE`) reste calculée par le moteur du LOT 2. **Un score élevé ne contourne pas un critère d'exclusion.** `jobs rank` masque donc par défaut les offres incompatibles. `--include-incompatible` sert uniquement au diagnostic.

Le seuil par défaut est `minimum_score` dans `config/searches.yaml` (généralement 60). On peut le remplacer avec `--min-score`. Lorsque plusieurs recherches sont actives, `--search ID` est obligatoire.

## Mise en service

1. Conserver la base du LOT 3, et appliquer la mise à jour sur une branche Git créée depuis `main` synchronisé.
2. Régénérer le verrou : `uv lock` puis `uv sync --extra dev`.
3. Vérifier Ruff/pytest.
4. Reconstruire Docker : `docker compose build app`.
5. Appliquer la nouvelle migration : `docker compose run --rm app job-assistant db upgrade`.
6. **Ne pas lancer `docker compose down -v`**, qui supprimerait le volume PostgreSQL.

La migration `0002` ajoute `job_reviews`, avec une référence vers `job_offers`. Elle ne recrée pas la table des annonces et ne supprime pas les 53 offres déjà collectées.

## Commandes

```powershell
# L'identifiant de recherche doit correspondre à config/searches.yaml
docker compose run --rm app job-assistant jobs rank --search ID_RECHERCHE --limit 20

# Inspection sans seuil de classement
docker compose run --rm app job-assistant jobs rank --search ID_RECHERCHE --min-score 0 --limit 50

# Afficher aussi les offres explicitement incompatibles
docker compose run --rm app job-assistant jobs rank --search ID_RECHERCHE --min-score 0 --include-incompatible

# Marquer une annonce intéressante
docker compose run --rm app job-assistant jobs review mirakl_labs 6266020004 --review-status SAVED --note "À examiner"

# Mettre à jour un suivi : la note existante est conservée si --note est omis
docker compose run --rm app job-assistant jobs review mirakl_labs 6266020004 --review-status APPLIED

# Consulter les décisions sauvegardées
docker compose run --rm app job-assistant jobs reviews --limit 30
docker compose run --rm app job-assistant jobs reviews --review-status SAVED
```

`SAVED`, `APPLIED` et `REJECTED` sont des **décisions personnelles**, distinctes du statut de publication `OPEN` / `POSSIBLY_CLOSED`. Une mise à jour d'annonce n'efface pas la décision. Aucune candidature n'est envoyée automatiquement.

## Limites connues

- Pas de sémantique LLM / embeddings pour le matching ; le LOT 2.2 conserve son extraction Ollama optionnelle lors de la collecte.
- Les descriptions peuvent contenir des compétences citées dans un contexte négatif ou non exigées : vérifier les raisons et le lien original.
- Pas encore de détection avancée des compétences requises vs facultatives, ni de regroupement multi-sites.
- Le classement recalcule les scores à la demande sur les offres `OPEN` ; il ne crée pas de table de résultats obsolètes.
- Les notes personnelles sont stockées en clair dans ta base PostgreSQL locale : ne pas y placer de secrets.
