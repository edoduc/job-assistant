# LOT 6.1 — Pilotage des collectes (v0.7.1)

## Objectif

La page `/runs` (« Collectes ») pilote les collectes sans demander d'accès
Docker au serveur web : activation de l'automatisation, collecte manuelle,
suivi en temps réel et erreurs.

## Installation / migration

```powershell
# Depuis une branche LOT 6.1 créée à partir de main (v0.7.0)
uv lock
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q

docker compose build app web scheduler
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
# Le worker doit rester démarré pour traiter aussi les commandes manuelles.
docker compose --profile automation up -d scheduler web
```

La migration `0004` ajoute `automation_control` et `collection_tasks`. Les
anciens `job_offers`, les notifications, les collectes et les suivis ne sont
pas supprimés. L'automatisation est **désactivée par défaut**, même si le worker
tourne. Cliquer sur « Activer » pour la relancer.

**Le service scheduler doit rester en marche** : le bouton « Désactiver »
suspend les collectes périodiques mais pas les demandes manuelles. Le
panneau indique « Worker non détecté » en cas d'absence de heartbeat récent.

## Comportement

- `POST /runs/automation` enregistre un état global en PostgreSQL.
- `POST /runs/manual` enregistre une demande durable `PENDING`.
- Le scheduler traite cette demande au prochain cycle (10 secondes au plus
  entre deux vérifications, hors activité prolongée du scheduler).
- La collecte manuelle force la récupération de **toutes les sources activées**
  sans modifier leur fréquence périodique.
- Les collectes automatiques ne ciblent que les sources arrivées à échéance.
- L'interface affiche `PENDING`, `RUNNING`, `SUCCESS`, `PARTIAL` ou `FAILED`,
  ainsi que le nombre de sources traitées et le nom de la source en cours.
- L'API `GET /runs/status` est interrogée toutes les 2,5 secondes quand la
  page est visible ; elle est en lecture seule et ne conserve pas les réponses
  en cache.
- Une contrainte PostgreSQL n'autorise qu'une tâche active à la fois.
  Le verrou consultatif PostgreSQL préexistant évite aussi un chevauchement
  avec `collect --save` en CLI.
- Si le worker redémarre, une tâche `RUNNING` interrompue est enregistrée
  comme `FAILED` et le bouton est de nouveau disponible. Une tâche `PENDING`
  reste en attente jusqu'au prochain démarrage du worker.
- Le bouton d'arrêt de l'automatisation ne coupe pas une collecte déjà lancée.
- L'instruction CLI `job-assistant-scheduler --once --force` reste une action
  ponctuelle explicite et n'est pas contrôlée par l'interrupteur web.

**Limites** : pas d'annulation d'une collecte en cours, ni de streaming
instantané des offres. La progression correspond au nombre de sources
terminées, non au nombre d'annonces. Une collecte manuelle peut rester en
attente si le worker n'est pas démarré ; le panneau le signale.

## Persistance et sauvegardes

Le volume Compose nommé `postgres_data` persiste après :

```powershell
docker compose stop
# ou : docker compose down     (sans -v)
docker compose --profile automation up -d db web scheduler
```

**Ne pas lancer `docker compose down -v`**. Cette commande supprimerait le
volume PostgreSQL. Le profil YAML actuel (`config/profile.yaml`) est un fichier
sur ton disque Windows, monté en lecture seule : il ne se trouve pas dans la
base. Les copies de CV du futur LOT 7 auront leur propre stockage persistant.

Créer une sauvegarde PostgreSQL :

```powershell
.\scripts\backup-db.ps1
```

Ce script utilise `pg_dump -Fc` dans le conteneur et `docker compose cp` vers
`backups/`. Conserver les sauvegardes **hors du dépôt Git** et idéalement
hors du disque principal. Ne pas stocker de sauvegarde dans GitHub.

La restauration sera une procédure séparée nécessitant une confirmation
explicite : restaurer sur une base existante peut écraser des données.

## Sécurité

- Le navigateur reste limité à `127.0.0.1:8000` par Docker Compose.
- L'interface ne monte pas `/var/run/docker.sock` et ne contrôle pas Docker.
- Les formulaires utilisent la vérification CSRF existante.
- Ne pas exposer directement l'interface à Internet : pas d'authentification.
