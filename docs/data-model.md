# Contrats métier — LOT 1

Tous les modèles utilisent **Pydantic v2** et rejettent les champs inconnus. `model_dump(mode="json")` permet l'export JSON et `model_validate()` l'import. Le domaine ne dépend ni de SQLAlchemy ni d'une API externe.

## Candidat : `Candidate`

| Champ | Type | Règle |
|---|---|---|
| `headline`, `summary` | string ou null | optionnels |
| `years_experience` | float ou null | 0 à 80 |
| `languages` | string[] | défaut `[]` |
| `experiences` | Experience[] | défaut `[]` |
| `education` | Education[] | défaut `[]` |
| `projects` | Project[] | défaut `[]` |
| `skills` | Skill[] | accepte aussi des chaînes simples du LOT 0 ; noms uniques sans tenir compte de la casse |

### `Experience`

- Obligatoires : `job_title`, `organization` (chaînes non vides).
- Optionnels : `start_date`, `end_date` (date ISO `AAAA-MM-JJ`), `description`.
- Listes : `achievements`, `technologies` (défaut `[]`).
- Si les deux dates sont présentes, `end_date` >= `start_date`.

### `Education`

- Obligatoires : `institution`, `qualification`.
- Optionnels : `field_of_study`, `start_date`, `end_date`, `description`.
- Même règle chronologique que pour l'expérience.

### `Project`

- Obligatoire : `name`.
- Optionnels : `description`, `url`.
- Listes : `technologies`, `achievements`.

### `Skill`

- Obligatoire : `name`.
- Optionnels : `category`, `level` (`BEGINNER`, `INTERMEDIATE`, `ADVANCED`, `EXPERT`), `years_practice` (0 à 80), `evidence`.
- Ancien format `skills: [Python, SQL]` automatiquement converti à `Skill(name=...)` au chargement.

## Recherche : `SearchProfile`

Format **inchangé** par rapport au LOT 0 : `id`, `name`, `enabled`, `target_roles`, `title_aliases`, `country_codes`, `remote_policies`, `include_unknown_remote`, `contract_types`, `seniority_levels`, `include_unknown_seniority`, `minimum_score`.

- `country_codes` ISO alpha-2 en majuscules et uniques.
- `minimum_score` compris entre 0 et 100.
- IDs de recherche uniques dans `SearchConfig`.
- `remote_policies` : `REMOTE`, `HYBRID`, `ONSITE`, `UNKNOWN`.
- `contract_types` : `CDI`, `CDD`, `FREELANCE`, `INTERNSHIP`, `UNKNOWN`.
- `seniority_levels` : `JUNIOR`, `MID`, `SENIOR`, `UNKNOWN`.

## Offre : `JobOffer`

| Champ | Type | Règle |
|---|---|---|
| `id` | UUID | UUID4 généré par défaut ; persistance déterministe à traiter au LOT 3 |
| `title`, `company`, `description` | string | non vides |
| `source_id`, `external_id` | string | non vides ; provenance obligatoire |
| `location_text` | string / null | localisation d'origine |
| `country_code` | ISO alpha-2 / null | inconnu par défaut |
| `remote_policy` | RemotePolicy | `UNKNOWN` par défaut |
| `contract_type` | ContractType | `UNKNOWN` par défaut |
| `seniority` | SeniorityLevel | `UNKNOWN` par défaut |
| `salary_min`, `salary_max` | float / null | positifs, max >= min si présents |
| `salary_currency`, `salary_period` | string / null | devise / périodicité non inférées |
| `published_at` | datetime avec timezone / null | inconnu si absent |
| `first_seen_at`, `last_seen_at` | datetime avec timezone | générées en UTC, `last_seen_at` >= `first_seen_at` |
| `status` | JobStatus | OPEN, POSSIBLY_CLOSED, CLOSED |
| `canonical_url` | string / null | lien source facultatif |

`JobOffer` est un modèle de transport, **pas encore une table SQL**. La déduplication réelle et l'identifiant durable seront ajoutés au LOT 3.

## Connecteurs

```python
class RawJob(StrictModel):
    source_id: str
    external_id: str
    payload: dict[str, Any]

class JobConnector(Protocol):
    async def fetch_jobs(self) -> list[RawJob]: ...
```

Le connecteur récupère une structure brute ; un **normaliseur séparé** la transforme en `JobOffer`. Le `DemoConnector` et `normalize_demo_job()` sont intentionnellement fictifs. Les adaptateurs réels viendront au LOT 2.

## Non compris dans le LOT 1

Pas de modèles SQL ni migrations, pas de `JobMatch` persistant, pas de calcul de score, pas d'accès HTTP, pas de génération de CV, pas de candidature.
