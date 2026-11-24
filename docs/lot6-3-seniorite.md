# LOT 6.3 — Expérience et séniorité (v0.7.3)

## Règles

- **0 à 2 ans d'expérience minimale obligatoire** → `JUNIOR`.
- **3 à 4 ans obligatoires** → `MID`.
- **5 ans et plus obligatoires** → `SENIOR`.
- Une durée seulement **souhaitée** (`ideally`, `preferred`, `souhaité`, etc.) n'est **pas** une exigence bloquante ; sans autre indication le niveau reste `UNKNOWN`.
- Les titres explicites `Senior`, `Lead`, `Principal`, `Junior` gardent la priorité sur la déduction à partir des années.
- Une séniorité hors des préférences du fichier de recherche entraîne `REVIEW`, et non une exclusion systématique. Les exclusions liées au métier, au pays, au contrat ou au télétravail explicites restent applicables.
- Une exigence obligatoire est comparée à `candidate.years_experience` (dans `config/profile.yaml`) **si ce champ est renseigné** : un déficit entraîne `REVIEW` et une pénalité limitée à **5 points par année manquante, plafonnée à 15**. Si les années du candidat ne sont pas renseignées, la situation est marquée `REVIEW` sans pénalité chiffrée. Les années souhaitées ne génèrent aucune pénalité.
- Les raisons d'évaluation sont affichées dans les classements et la fiche de l'annonce. Ce n'est pas encore une analyse LLM ; des formulations ambiguës peuvent être mal interprétées.

## Déploiement

Aucune migration de base n'est requise. Reconstruire les trois images Python :

```powershell
docker compose build app web scheduler
docker compose --profile automation up -d --no-deps --force-recreate web scheduler
```

Les offres déjà persistées conservent leur ancienne classification jusqu'à leur prochaine collecte ou réimportation : la prochaine collecte d'une offre modifiée par cette nouvelle extraction actualisera le contenu canonique et son empreinte. Les résultats de *classement* sont calculés à la demande à partir du profil courant.

Pour renseigner l'expérience dans `config/profile.yaml` :

```yaml
candidate:
  years_experience: 1.5
  # conserver les autres sections existantes : skills, experiences, projects…
```

Ne remplacez pas le profil existant par cet exemple. Les tests métier ne doivent pas dépendre de la configuration personnelle.

## Limites

Les durées dans les descriptions ne constituent pas toujours une expérience professionnelle minimale. La reconnaissance s'appuie sur des indices textuels explicites et reste perfectible. Le matching LLM prévu après le profil enrichi apportera une analyse plus contextuelle, sans remplacer les contrôles sur les critères objectifs.
