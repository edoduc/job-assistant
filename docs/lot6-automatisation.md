# LOT 6 — Automatisation et notifications locales (v0.7.0)

## Mise en route

Le service `scheduler` est **désactivé par défaut** via le profil Docker Compose
`automation`. Les collectes manuelles restent disponibles.

1. Vérifier que la version LOT 5 a été fusionnée dans `main`.
2. Appliquer l'archive LOT 6 dans la nouvelle branche `feat/lot6-automation`.
3. Exécuter `uv lock`, `uv sync --extra dev`, Ruff et pytest.
4. Construire les images : `docker compose build app web scheduler`.
5. Migrer sans supprimer le volume PostgreSQL :
   `docker compose run --rm app job-assistant db upgrade`.
6. Démarrer l'interface : `docker compose up -d web`.
7. Activer le scheduler :
   `docker compose --profile automation up -d scheduler`.
8. Examiner les logs : `docker compose logs -f scheduler`.
9. Ouvrir `http://127.0.0.1:8000/notifications`.

Pour stopper l'automatisation sans affecter PostgreSQL ni l'interface :
`docker compose stop scheduler`.

## Politique de collecte

- Seules les sources `enabled: true` de `config/sources.yaml` sont traitées.
- La fréquence vient de `poll_interval_minutes` (minimum : 15 minutes).
- Le scheduler vérifie les échéances toutes les 60 secondes : les horaires sont
  approximatifs, et la durée des collectes peut retarder une nouvelle passe.
- L'horodatage de la dernière tentative est lu dans les tables `source_runs`
  et `collection_runs` : les échéances survivent aux redémarrages.
- Une erreur d'API compte comme une tentative et respecte également l'intervalle,
  ce qui évite les requêtes en boucle.
- Le verrou consultatif PostgreSQL empêche une collecte programmée et une collecte
  manuelle `collect --save` de s'exécuter simultanément. Le verrou fonctionne
  également si plusieurs conteneurs scheduler sont démarrés.
- Les sources en échec ne causent pas de fermeture d'annonces.
- La collecte de base n'utilise pas de LLM ; les options LLM manuelles restent
  disponibles séparément.

## Notifications

Une notification est créée pour chaque couple *(offre nouvellement insérée,
recherche active)* seulement si l'offre est `COMPATIBLE` ou `REVIEW` et si son
score atteint `minimum_score` de `config/searches.yaml`. Une clé unique empêche
les alertes dupliquées pour ce couple. Les offres déjà en base avant activation
ne sont pas notifiées rétroactivement. Les modifications et réapparitions ne
créent pas de nouvelle alerte dans cette version.

La page `/notifications` liste les alertes, permet de voir uniquement les non
lues et de marquer une notification comme lue. Le formulaire est protégé par
le jeton CSRF du LOT 5. Rien n'est envoyé à un service externe.

## Test contrôlé

Pour forcer **une seule passe** sur toutes les sources actives :

```powershell
docker compose run --rm app job-assistant-scheduler --once --force
```

Sans `--force`, une passe ne collecte que les sources arrivées à échéance :

```powershell
docker compose run --rm app job-assistant-scheduler --once
```

Ne pas activer simultanément un autre scheduler pour ce test si ce n'est pas
nécessaire ; le verrou empêcherait une exécution concurrente.

## Limites

- L'application est personnelle et locale, sans authentification : ne pas
  exposer le port 8000 sur Internet.
- PostgreSQL est requis pour le verrou inter-processus. SQLite est réservé aux tests.
- Les notifications ne sont **pas** des alertes par e-mail ni des candidatures.
- Le fichier `config/profile.yaml` doit contenir un profil valide et les
  fichiers de recherches et de sources doivent être montés dans le conteneur.
- Les erreurs de validation de configuration sont consignées dans les journaux
  du scheduler ; les erreurs par source apparaissent dans l'historique web.
