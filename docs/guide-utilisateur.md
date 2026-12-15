# Guide utilisateur

L’application est accessible localement à `http://127.0.0.1:8000` après [démarrage](installation.md).

## Tableau de bord

La page d’accueil résume les annonces, les favoris, les rejets et les collectes récentes. Les chiffres proviennent de la base PostgreSQL.

## Collectes

La page `/runs` regroupe les sources, l’historique, les erreurs, l’état du worker, l’interrupteur de collecte automatique et le bouton de collecte manuelle. Un chargement et un suivi de progression indiquent les tâches en cours. Le **scheduler doit tourner** pour exécuter ces demandes. La désactivation de l’automatisation n’empêche pas une collecte déclenchée manuellement.

Une source peut produire zéro offre ciblée tout en ayant récupéré des annonces hors métier. Certains flux sont partiels : ne pas interpréter leurs résultats comme un inventaire exhaustif du marché.

## Annonces

La page `/jobs` présente les annonces enregistrées avec les colonnes **Intitulé**,
**Entreprise**, **Lieu**, **Expérience**, **Contrat**, **Télétravail**, **Scores**
(compétences / aspirations), **Lu** et **CV**. Les valeurs inconnues restent affichées
« Non renseigné » ; une valeur inconnue n'est jamais affichée comme zéro ou comme
absence de télétravail. La date « Lu » correspond à la
première consultation de l'annonce. La date « CV » restera vide jusqu'à la mise
en place de la génération de CV.

Les étoiles permettent d'ajouter ou de retirer une offre des favoris sans recharger
la page ni perdre la position de défilement. Les filtres portent sur l'intitulé,
l'entreprise, la ville, le contrat et le télétravail ; deux cases à cocher
permettent de n'afficher que les favoris ou que les annonces rejetées.
On peut trier par l'un des deux scores, indépendamment, et afficher 10, 25,
50 ou 100 offres par page.

L'import manuel par URL ou par texte n'exige pas de renseigner le lieu. Il
enregistre la nouvelle annonce, puis demande une analyse LLM en arrière-plan.
La première ouverture d'une fiche sans résultat déclenche également une analyse.
Les visites suivantes affichent le dernier résultat disponible. Le bouton
**Réanalyser** reste toujours utilisable ; une erreur ne remplace pas une
précédente analyse réussie. Pendant une analyse, un écran de chargement bloque
les actions de la fiche et le navigateur interroge automatiquement son statut.
L'analyse s'affiche dès sa fin, sans rafraîchissement manuel.

L'analyse peut compléter un champ inconnu à partir d'une citation exacte de l'annonce.
Une valeur structurée fiable de la source et une correction manuelle sont prioritaires.
Les plages d'expérience restent des plages ; une biographie d'entreprise ne devient pas
une exigence candidat. Les contradictions non résolues sont signalées « Ambigu, à
confirmer » et l'analyse ne lance jamais une nouvelle analyse payante après édition.

Le bouton **Aperçu** sépare les **données exploitées** (les six champs utilisés par
l'application) des **données brutes de la source**. Les réponses API JSON, entrées
RSS XML, pages HTML d'import manuel et valeurs collées sont conservées avant
normalisation, après retrait des clés/secrets. Le bouton Copier copie le snapshot.
Pour les anciens enregistrements ou les connecteurs sans réponse brute individualisée,
l'interface l'indique au lieu de présenter une reconstruction comme réponse source.

Le bouton **Modifier l'annonce**, à côté de Supprimer, ouvre un formulaire pour
l'intitulé, l'entreprise, le lieu, l'expérience, le contrat et le télétravail. Effacer
un champ marque sa valeur comme invalidée ; cela n'altère pas les données brutes.
Les corrections sont persistantes et protégées contre les collectes/analyse futures.
L'analyse peut nécessiter une actualisation ; elle n'est pas relancée automatiquement.

Le bouton **Prompt** affiche les deux prompts de l'appel d'analyse (prompt système et
prompt utilisateur contenant le profil et l'offre). Chacun s'affiche d'abord en
**Aperçu**, avec le Markdown mis en forme (titres, gras, listes) ; **Modifier** donne
accès au texte brut. **Enregistrer les
modifications** les fixe pour cette annonce ; **Rétablir le prompt d'origine** revient
au prompt par défaut. Cette modification ne change ni le profil YAML ni les
instructions par défaut. Pour conserver la répartition des tokens, garder les balises
`<profil_candidat>` et `<offre_emploi>` du prompt utilisateur. Les prompts demandent une
réponse en français, quelle que soit la langue de l'annonce.

Sous les boutons, une barre occupant la moitié de la largeur présente les tokens
du profil, de l'annonce, des instructions et la réponse maximale réservée,
définie dans les paramètres LLM. Le comptage utilise Ollama et le tokenizer
du modèle configuré, sans approximation par caractères. Le total du prompt
conversationnel inclut son gabarit et les rôles. Le coût de cet encadrement
est rattaché à « Instructions » pour que les segments et le total concordent.
Lorsqu'un comptage exact n'est pas possible, l'interface l'indique.
Après édition d'un prompt personnalisé, la répartition est actualisée avant
l'envoi. Aucun texte n'est tronqué avant l'envoi à Ollama :
si le prompt et la réponse réservée dépassent la fenêtre de contexte, un
avertissement apparaît et Ollama peut ignorer le début du prompt.

La fiche permet de **Supprimer l'annonce** : elle devient `REJECTED` en base,
disparaît de la liste habituelle et n'est pas réactivée par une collecte de
la même source. Le filtre **Rejetées** permet de consulter et de restaurer une
offre. L'ancien suivi de candidature est retiré de l'interface.

La page `/duplicates` présente des **rapprochements possibles**, sans fusion ni suppression automatique des annonces.

## Classement et analyses locales

`/ranking` applique les règles de correspondance aux offres et au profil : intitulé, pays, contrat, télétravail, compétences et expérience. Le score n’est ni une probabilité d’embauche, ni une certification de maîtrise.

Depuis une fiche d'annonce, **Analyser** lance une tâche asynchrone. Le résultat
est organisé en quatre rubriques : missions principales, adéquation aux aspirations,
compétences demandées (démontrées, incertaines, explicitement absentes) et
commentaires additionnels. Les éléments factuels retenus doivent être étayés
par des extraits de l'annonce et du profil. Depuis le classement, une analyse groupée des premières offres est disponible. L’application conserve le dernier résultat réussi et le réaffiche jusqu’à une nouvelle analyse réussie. En cas d’erreur, une nouvelle tentative peut être demandée. Les contraintes métier objectives restent prioritaires sur le LLM.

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

Chaque fiche et chaque catégorie du profil indiquent leur nombre de tokens à
côté du compteur d'entrées, à partir du tokenizer du modèle sélectionné. Les
comptages portent exclusivement sur les informations enregistrées et sont
recalculés après une modification. La somme des fiches prises isolément peut
différer légèrement du total du profil en raison des frontières de tokenisation.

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
docker compose run --rm app job-assistant collect --source exemple_smartrecruiters --diagnostics --show-incompatible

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

La page **Paramètres** comporte un seul jeu de réglages LLM pour toutes les tâches. Le sélecteur de modèle affiche les
modèles installés dans Ollama ; les modèles manquants sont désactivés. Le curseur
de contexte propose uniquement les paliers du modèle choisi. Les paramètres
sont enregistrés dans `config/llm.yaml`.

Sur la fiche d'une annonce, **Analyser** ou **Réanalyser** est toujours possible.
Une analyse terminée reste visible pendant une nouvelle tentative ; elle n'est
remplacée qu'après réussite. Si Ollama échoue, le résultat précédent est conservé.
