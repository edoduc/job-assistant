# Job Assistant — LOT 1 (v0.2.0)

Application personnelle pour rechercher des offres d'emploi **junior en IA**, partout en **France**, en **CDI/CDD**, avec télétravail **hybride ou intégral**.

**Statut : LOT 1 livré.** Modèles métier Pydantic, fichiers YAML vérifiés, contrat de connecteur et démonstration fictive. **Aucune collecte réelle d'offres, aucun classement IA, aucune table métier PostgreSQL** dans cette version. Ils arrivent dans les lots suivants.

## 1. Mise à jour depuis LOT 0 (Windows + Docker Desktop + WSL2)

**Conserver** vos fichiers personnels `config/profile.yaml` et `.env` et le volume PostgreSQL. **Ne pas exécuter** `docker compose down -v` : cela supprime le volume de base de données.

1. Faire une sauvegarde de l'ancien dossier `job-assistant` (par exemple `job-assistant-lot0-backup`).
2. Décompresser cette archive LOT 1 dans un **nouveau dossier**, en ouvrant le sous-dossier `job-assistant` contenant `compose.yaml`.
3. Copier depuis l'ancien dossier vers le nouveau : `.env` et `config/profile.yaml`.
4. **Important :** si l'ancien PostgreSQL contient des données à préserver, ne pas supprimer l'ancien dossier/projet Compose ou son volume. La base du LOT 1 est un simple service de test, sans tables métiers. Pour réutiliser exactement l'ancien volume, garder le même nom de projet Compose en utilisant le même chemin de dossier ou configurer explicitement `COMPOSE_PROJECT_NAME`; l'utilisation d'un nouveau dossier crée généralement un nouveau projet et donc un nouveau volume. Pour ce LOT, on peut aussi démarrer une nouvelle base de test sans conséquence fonctionnelle.
5. Ouvrir PowerShell dans le nouveau dossier et exécuter :

```powershell
New-Item -ItemType Directory -Force data | Out-Null
docker compose config --quiet
docker compose build
docker compose up -d db
docker compose run --rm app job-assistant health
docker compose run --rm app python -m pytest -q
```

Si vous partez de zéro, créer les fichiers privés :

```powershell
Copy-Item .env.example .env
Copy-Item config/profile.example.yaml config/profile.yaml
```

Aucun Python installé sur Windows n'est nécessaire. Docker Desktop doit être démarré en mode conteneurs Linux.

## 2. Démonstrations utilisables

```powershell
# Toutes les anciennes commandes LOT 0 fonctionnent encore
docker compose run --rm app job-assistant --version
docker compose run --rm app job-assistant config check
docker compose run --rm app job-assistant db check
docker compose run --rm app job-assistant health

# NOUVEAU LOT 1 : afficher une offre entièrement fictive normalisée en JSON
docker compose run --rm app job-assistant domain demo

# Vérifier le profil complet d'exemple sans modifier votre profil privé
docker compose run --rm -e PROFILE_CONFIG_PATH=/app/config/profile.demo.yaml app job-assistant config check

# Qualité et tests
docker compose run --rm app python -m pytest -q
docker compose run --rm app ruff check src tests
```

La commande `domain demo` simule un fournisseur (en mémoire, **pas** de réseau) puis transforme l'annonce brute en `JobOffer` typé. On peut observer `remote_policy`, `contract_type`, `seniority`, les champs inconnus à `null`, ainsi que la provenance (`source_id`, `external_id`).

## 3. Comment éditer son profil

Fichier privé : `config/profile.yaml`. Exemple complet et fictif : `config/profile.demo.yaml`.

Au LOT 0 :

```yaml
skills: [Python, SQL]
```

Au LOT 1, **ce format reste accepté**, et la version enrichie est possible :

```yaml
skills:
  - name: Python
    category: Programmation
    level: INTERMEDIATE
    years_practice: 1.5
    evidence: "Projet personnel de démonstration"
```

La liste complète des champs disponibles est décrite dans [`docs/data-model.md`](docs/data-model.md). Les expériences doivent inclure `job_title` et `organization`; les formations, `institution` et `qualification`; les projets, `name`. Les dates s'écrivent `AAAA-MM-JJ`. Les niveaux possibles d'une compétence sont `BEGINNER`, `INTERMEDIATE`, `ADVANCED` et `EXPERT`.

**Compatibilité :** les listes de compétences au format LOT 0 sont prises en charge. Les structures libres d'expériences/formations/projets du LOT 0 sont maintenant validées : si vos anciennes entrées utilisaient d'autres noms de champs, ajustez-les selon la documentation avant de lancer `health`.

La configuration de recherche `config/searches.yaml` et ses clés n'ont pas changé. Les cinq métiers, la séniorité junior, CDI/CDD, la France, hybride/remote et le score minimum 60 sont conservés.

## 4. Structure du code

```text
src/job_assistant/
  core/config.py           # Chargement YAML (inchangé)
  domain/
    base.py                # StrictModel
    enums.py               # Enums métier
    skills.py              # Skill
    candidate.py           # Candidate, Experience, Education, Project
    search.py              # SearchProfile, SearchConfig
    job.py                 # JobOffer canonique
    models.py              # Imports rétrocompatibles LOT 0
    demo.py                # Transformateur fictif démonstration
  connectors/
    base.py                # RawJob et JobConnector (Protocol)
    demo.py                # DemoConnector en mémoire, sans HTTP
  persistence/health.py    # Vérification PostgreSQL LOT 0
  cli.py                   # CLI LOT 0 et commande domain demo
config/
  searches.yaml            # Critères de recherche
  profile.example.yaml     # Exemple vide
  profile.demo.yaml        # Exemple enrichi FICTIF
  sources.yaml             # Fournisseurs désactivés, LOT 2
```

## 5. Vérifications et dépannage

- `Configuration OK` : recherche et profil passent la validation.
- `PostgreSQL OK : SELECT 1` : connexion PostgreSQL disponible.
- `domain demo` : imprime un JSON incluant `"source_id": "demo_local"`.
- `python -m pytest -q` : **25 tests** inclus, dont les anciens tests LOT 0.
- Après modification du code, relancer `docker compose build`; les YAML sont montés en lecture seule et relus à chaque commande.
- `docker compose ps`, `docker compose logs db` : diagnostics PostgreSQL.
- `docker compose down` : arrête sans effacer les données ; `docker compose down -v` : **SUPPRIME le volume PostgreSQL**, à éviter.

## 6. Prochains lots

- **LOT 2 :** vrais connecteurs Greenhouse / Lever et normalisation de leurs réponses.
- **LOT 3 :** PostgreSQL métier, migrations, upsert et déduplication.
- **LOT 4 :** filtrage des contraintes, scoring et export d'annonces pertinentes.

Aucune collecte non autorisée sur LinkedIn ou Indeed n'est implémentée.
