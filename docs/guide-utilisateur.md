# Guide utilisateur

L’application est accessible localement à `http://127.0.0.1:8000` après [démarrage](installation.md).

## Tableau de bord

La page d’accueil résume les annonces, le suivi et les collectes récentes. Les chiffres proviennent de la base PostgreSQL.

## Collectes

La page `/runs` regroupe les sources, l’historique, les erreurs, l’état du worker, l’interrupteur de collecte automatique et le bouton de collecte manuelle. Un chargement et un suivi de progression indiquent les tâches en cours. Le **scheduler doit tourner** pour exécuter ces demandes. La désactivation de l’automatisation n’empêche pas une collecte déclenchée manuellement.

Une source peut produire zéro offre ciblée tout en ayant récupéré des annonces hors métier. Certains flux sont partiels : ne pas interpréter leurs résultats comme un inventaire exhaustif du marché.

## Annonces

La page `/jobs` liste les annonces enregistrées. La collecte n’enregistre que les offres dont l’intitulé correspond à au moins une recherche active ; les annonces **ajoutées volontairement** sont une exception à cette règle. Les critères de séniorité, de contrat et de télétravail interviennent dans la compatibilité, non dans la décision initiale de stockage par métier.

Utiliser le formulaire d’import pour coller une URL HTTPS publique : l’application tente les API de recrutement reconnues, les données structurées `JobPosting` et l’inspection HTML. Si l’extraction échoue, renseigner le titre, l’entreprise et la description dans le formulaire manuel. Les sites protégés ou les contenus JavaScript non présents dans le HTML initial ne sont pas toujours exploitables.

Sur la fiche `/jobs/{id}`, lire la synthèse, les missions, le score indicatif, les correspondances et les points à vérifier. Le lien vers l’annonce originale reste disponible. Le suivi permet de marquer une offre `SAVED`, `APPLIED` ou `REJECTED` ; cela **n’envoie pas de candidature**.

La page `/duplicates` présente des **rapprochements possibles**, sans fusion ni suppression automatique des annonces.

## Classement et analyses locales

`/ranking` applique les règles de correspondance aux offres et au profil : intitulé, pays, contrat, télétravail, compétences et expérience. Le score n’est ni une probabilité d’embauche, ni une certification de maîtrise.

Depuis une fiche d’annonce, **Analyser avec Ollama** lance une tâche asynchrone. Le résultat comprend une synthèse, les exigences et des preuves extraites des textes de l’offre et du profil. Depuis le classement, une analyse groupée des premières offres est disponible. L’application conserve le résultat et le réutilise si les données et le modèle n’ont pas changé. En cas d’erreur, une nouvelle tentative peut être demandée. Les contraintes métier objectives restent prioritaires sur le LLM.

## Profil candidat

Dans `/profile`, éditer les informations personnelles utiles à la recherche, les expériences détaillées, projets, formations, compétences, qualités et langues. Les modifications créent des versions conservées dans PostgreSQL ; une ancienne version peut être restaurée.

Les PDF numériques et DOCX sont importables. L’application extrait du texte et propose certaines informations, notamment les compétences : **valider explicitement les propositions** avant de les ajouter. Les documents originaux sont conservés dans `data/profile-documents/` sur Windows et ne font pas partie du dump PostgreSQL. L’OCR des PDF scannés n’est pas garanti.

Après le premier enregistrement du profil web, sa version PostgreSQL devient prioritaire sur `config/profile.yaml` pour le classement et les notifications.

## Notifications

`/notifications` présente les alertes locales associées aux nouvelles offres pertinentes pour des recherches actives, à leur statut et au seuil `minimum_score`. Une offre enregistrée ne génère pas nécessairement une notification. Les offres déjà présentes ne déclenchent pas rétroactivement de nouvelles alertes.

## Commandes en ligne utiles

```powershell
# Collecter sans modifier PostgreSQL
docker compose run --rm app job-assistant collect --source alten --diagnostics --show-incompatible

# Collecter et enregistrer les annonces ciblées
docker compose run --rm app job-assistant collect --save --diagnostics

# Consulter et classer
docker compose run --rm app job-assistant jobs list
docker compose run --rm app job-assistant jobs rank --search ai_junior_france --min-score 0
docker compose run --rm app job-assistant runs list

# Examiner les anciennes offres hors cible, sans suppression
docker compose run --rm app job-assistant jobs prune-off-target
```

La commande `jobs prune-off-target --apply` supprime des données : effectuer une sauvegarde et examiner l’aperçu avant toute utilisation.
