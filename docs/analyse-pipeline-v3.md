# Analyse d'offres : un conseiller en un seul appel

Le modèle joue le rôle d'un conseiller personnel du candidat : il analyse l'offre au regard du parcours complet, juge lui-même la correspondance par le sens et non par une comparaison de chaînes, puis recommande ou non de candidater. Le code ne vérifie pas la pertinence de ses réponses ; il valide seulement la forme JSON et les valeurs autorisées.

## Un seul appel

`semantic/ollama.py` envoie un appel unique, avec Ollama ou Hugging Face selon le modèle choisi. Les textes sont dans `semantic/prompts.py` :

- le **prompt système** `SYSTEM` : rôle de conseiller, méthode en cinq sections (missions, compatibilité technique, compatibilité avec les envies, informations diverses, conclusion), évaluation chiffrée sur deux scores indépendants, règles de rédaction (puces courtes, 250 à 400 mots au total), extraction des informations factuelles de l'offre (`offer_facts`), format de sortie JSON et valeurs imposées ;
- le **prompt utilisateur** `USER_TEMPLATE`, rempli en une seule passe : le profil dans les balises `<presentation>`, `<experiences>`, `<formations>`, `<projets>`, `<competences>` (compétences puis langues) et `<qualites>`, puis l'offre (intitulé, entreprise, localisation, type de contrat, description complète) dans `<offre_emploi>`. Chaque expérience porte une ligne `Durée` calculée par le code à partir des dates du profil. Une rubrique vide est indiquée « Non renseigné. ».

Il n'y a ni plafond de taille sur l'offre ou le profil, ni demande de citations exactes. L'ancienne méthode en trois étapes et son réglage `analysis_mode` ont été supprimés ; un `llm.yaml` ou une analyse en attente qui contient encore cette clé reste lisible (la clé est ignorée).

## Réponse attendue

La réponse suit le schéma `Analysis` (`semantic/ollama.py`) ; toutes les clés sont obligatoires, avec `null` ou un tableau vide en l'absence d'information. Chaque élément de tableau est une puce courte (300 caractères au plus, 10 puces au plus par tableau).

| Clé | Contenu |
| --- | --- |
| `offer_facts` | ville, expérience minimale, contrat, télétravail normalisés, pour remplir les champs de l'annonce |
| `missions` | `context`, `objectives`, `main_tasks`, `technologies`, `potential_tasks` (déduites), `job_nature` |
| `technical_fit` | `score`, `matching_skills`, `transferable_skills`, `differentiating_strengths`, `missing_skills`, `unconfirmed_skills`, `blocking_requirements` |
| `career_fit` | `score`, `positive_aspects`, `negative_aspects`, `learning_opportunities`, `career_perspectives` |
| `additional_information` | entreprise, secteur, localisation, contrat, durée, début, rémunération, télétravail (texte ou `null`) ; avantages, contraintes, questions pour le recruteur |
| `conclusion` | `recommendation`, `confidence`, arguments principaux, points de vigilance, titre de CV, expériences, projets et compétences à valoriser |

Valeurs imposées : `recommendation` (`strongly_recommended`, `recommended`, `conditional`, `low_priority`, `not_recommended`) et `confidence` (`low`, `medium`, `high`), toutes deux nullables. Les scores vont de 0 à 100 ou valent `null` ; le code les arrondit au multiple de 5.

## Affichage

La fiche d'annonce porte les titres de section et traduit les valeurs imposées ; les tableaux vides et les champs `null` sont masqués. Elle affiche les deux scores avec une barre, puis : 1. Missions, 2. Compatibilité avec ton profil technique (correspondances, atouts, lacunes, éléments à confirmer, prérequis bloquants), 3. Compatibilité avec tes envies, 4. Informations diverses, 5. Conclusion et recommandation. Les analyses faites avec l'ancien format restent affichables jusqu'à la prochaine analyse.

## Ce que le code ajoute

- Les valeurs déjà connues par la collecte (contrat, télétravail, expérience obligatoire) priment sur `offer_facts` ; le modèle complète les champs vides, qui alimentent la liste et la fiche.
- `skills_score` (compatibilité technique) et `aspirations_score` (compatibilité avec les envies) reprennent les deux scores, qui restent indépendants, et alimentent les colonnes et le tri de la liste. `score`, utilisé par le classement, vaut le score technique, ou le score des règles s'il est absent.
- La compatibilité objective (pays, contrat, modalité) est conservée. Elle passe à « à vérifier » si le modèle signale un prérequis bloquant ou une compétence à confirmer, et une annonce importée à la main n'est plus exclue sur son seul intitulé lorsque la recommandation n'est pas défavorable.
- Une réponse tronquée ou invalide est retentée une fois avec une demande plus courte, puis l'analyse échoue avec un message lisible.

La réponse visée est courte (250 à 400 mots) : une réponse maximale de 2048 tokens suffit pour un modèle classique, davantage pour un modèle de raisonnement. Pour Ollama, prévoir une fenêtre de contexte d'au moins 16 384 tokens, car tout le profil est envoyé.

## Personnalisation des prompts

La popup **Prompt** de la fiche montre les deux messages de l'appel, avec la répartition exacte des tokens (profil, annonce, instructions, réponse réservée) pour un modèle Ollama. Chaque prompt s'affiche d'abord en **Aperçu** : titres, gras, italique, code, listes et séparateurs Markdown sont mis en forme, tandis que les balises comme `<offre_emploi>` restent visibles telles quelles. Le bouton **Modifier** bascule vers le texte brut éditable ; l'aperçu se met à jour au retour. L'aperçu construit des éléments de page à partir du texte, jamais du HTML, donc une annonce ne peut pas y injecter de code. **Enregistrer** fixe des prompts personnalisés pour cette annonce ; « Rétablir le prompt d'origine » revient au prompt par défaut. La répartition n'est calculée que si le prompt utilisateur conserve les balises `<profil_candidat>` et `<offre_emploi>`. Le schéma de réponse reste imposé, quel que soit le prompt.

## Import

« Import par URL » ne demande qu'une URL HTTPS. Le scraping existant tente d'en extraire réellement les données ; en cas d'échec, la saisie manuelle permet une URL, l'intitulé, l'entreprise, la ville et le contrat facultatifs, et la description. Le site distant peut refuser l'extraction (anti-bot, JavaScript, authentification), auquel cas une saisie manuelle demeure nécessaire.

## Limites

Les tests utilisent des réponses simulées. Le résultat dépend fortement du modèle : un petit modèle local suit mal une consigne aussi longue et un schéma aussi détaillé, et peut se montrer trop indulgent. Les scores sont des évaluations qualitatives, pas des probabilités d'embauche, et les résultats doivent être relus avant une candidature.
