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

Dans `/profile`, renseigner la **présentation professionnelle et les objectifs** dans un seul
champ libre, puis ajouter autant d'expériences, formations, projets, langues
et liens professionnels que nécessaire. Les informations sont en **lecture seule**
par défaut. Cliquer sur **Modifier** pour ouvrir le formulaire, puis **Enregistrer**
ou **Annuler**. Les fiches disposent aussi d'une action **Supprimer** avec confirmation.
Les descriptions détaillées
servent au matching et pourront servir à la rédaction de CV ciblés.

- **Expériences** : intitulé du poste, employeur, URL, début/fin au format mois-année,
  missions et réalisations.
- **Formations** : diplôme ou certification, établissement, site web, spécialisation,
  dates et enseignements/réalisations.
- **Projets** : nom, URL, description et réalisations.
- **Langues** : langue, niveau, description facultative.
- **Compétences et qualités** : un seul champ de texte par section, avec les valeurs
  séparées par des virgules (ex. `Python, Docker, PyTorch`). Les doublons sont
  supprimés lors de l'enregistrement ; le YAML conserve des listes structurées.
- **Liens** : intitulé et URL.

Le nombre de caractères s'affiche sous chaque champ texte. Enregistrer une fiche
modifie immédiatement **`config/profile.yaml`** ; PostgreSQL n'est pas utilisé
pour le profil. Les dates sans fin correspondent aux expériences ou formations
en cours.

En bas de page, trois lignes discrètes indiquent le **modèle LLM**, sa
fenêtre de contexte configurée et le nombre de tokens du profil enregistré.
Le comptage est déclenché après chargement de la page, jamais pendant la saisie.
Il exclut l'annonce et les instructions de matching.

### Importer ponctuellement un CV

Sélectionner un PDF contenant du texte ou un DOCX. Ollama propose des expériences,
formations, projets, langues, compétences, qualités et liens. Les propositions sont
**modifiables** et **sélectionnables individuellement**. Confirmer les propositions
voulues ; les doublons sont comparés aux informations déjà présentes. Les descriptions
des fiches existantes ne sont pas écrasées silencieusement.

Le fichier importé et sa transcription ne sont pas enregistrés par la nouvelle
interface, ni sur disque, ni en PostgreSQL. Fermer la page de propositions sans
valider n'ajoute rien au profil. Les PDF scannés nécessitant un OCR ne sont pas
pris en charge.

### Scores Ollama sur une annonce

L'analyse locale fournit deux scores indépendants : **compatibilité des compétences**
(au regard des exigences extraites de l'annonce) et **adéquation aux aspirations**
(au regard de la présentation professionnelle). Chaque correspondance est liée à
un extrait réel de l'annonce et, le cas échéant, du profil. En l'absence de
preuves suffisantes, la dimension est marquée « Non évaluée » plutôt que de
présenter une certitude injustifiée. Ces scores restent indicatifs.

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

## Paramètres Ollama

La page **Paramètres** comporte deux ensembles de réglages : l'analyse des
annonces et les documents (CV/lettres). Le sélecteur de modèle affiche les
modèles installés dans Ollama ; les modèles manquants sont désactivés. Le curseur
de contexte propose uniquement les paliers du modèle choisi. Les paramètres
sont enregistrés dans `config/llm.yaml`.

Sur la fiche d'une annonce, **Analyser** ou **Réanalyser** est toujours possible.
Une analyse terminée reste visible pendant une nouvelle tentative ; elle n'est
remplacée qu'après réussite. Si Ollama échoue, le résultat précédent est conservé.
