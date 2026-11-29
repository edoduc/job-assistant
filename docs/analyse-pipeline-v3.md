# Analyse d'offres : une étape ou trois étapes

Le paramètre `analysis_mode` (Paramètres, liste **Méthode d'analyse des annonces**) choisit la méthode. Dans les deux cas, le modèle juge lui-même la correspondance entre le profil et l'offre, par le sens et non par une comparaison de chaînes ; le code ne vérifie pas la pertinence de ses réponses.

## Méthode `single` (défaut) : un seul appel

`semantic/ollama.py` envoie en un appel le prompt système `SYSTEM` et un message utilisateur contenant l'offre (métadonnées JSON et description complète), le profil complet, puis un court rappel final. La réponse suit le schéma `Response` : faits de l'offre, missions, compétences et aspirations avec justification puis évaluation. Il n'y a ni plafond de taille sur l'offre ou le profil, ni demande de citations exactes.

## Méthode `staged` : trois étapes

Le moteur interroge l'instance Ollama **locale** en plusieurs appels.

1. **Extraction (un appel)** : lit l'annonce sans le CV et renvoie, en français, la ville, l'expérience minimale, le contrat, le télétravail, les missions, les compétences demandées et quelques commentaires.
2. **Jugement des compétences (un appel par compétence)** : le profil complet est placé en tête du prompt (Ollama réutilise son cache entre les appels). Le modèle nomme l'élément du profil concerné, justifie, puis conclut `MATCH`, `GAP` ou `UNKNOWN`.
3. **Jugement des missions (un appel par mission)** : chaque mission est confrontée à la présentation et aux objectifs du candidat (`MATCH`, `MISMATCH`, `UNKNOWN`).

Le code se limite à valider la forme JSON et les valeurs autorisées, à faire primer les valeurs déjà connues par la collecte (contrat, télétravail, expérience obligatoire) et à conserver les règles de compatibilité objectives. Les scores de compétences et d'aspirations sont la part de `MATCH` parmi les éléments jugés ; ils restent `Non évaluée` tant que tout est `UNKNOWN`.

La fenêtre de contexte configurée n'est pas une garantie de qualité. Un petit modèle peut oublier un élément présent dans le profil ou justifier un rapprochement par un mauvais élément : les justifications affichées permettent de le repérer. Les résultats restent indicatifs et doivent être relus avant une candidature.

## Diagnostic

La fiche d'annonce affiche un panneau « Diagnostic de l'analyse » lorsqu'une analyse réussit. Il comporte les fragments du profil utilisés et, pour chaque appel et chaque tentative : `done_reason`, `prompt_eval_count`, `eval_count`, `total_duration`, erreurs de validation et réponse brute complète. Ces informations sont enregistrées **dans la base locale** avec le résultat : elles peuvent contenir le CV. Ne pas partager les exports de diagnostic sans les expurger. L'erreur de l'étape d'extraction est conservée dans la fiche d'analyse échouée si elle échoue deux fois.

Si un jugement échoue deux fois, la compétence ou la mission concernée reste `UNKNOWN` (« Non évalué par le modèle ») et le reste de l'analyse est conservé. Les scores restent indicatifs et ne doivent pas être considérés comme une probabilité d'embauche.

## Personnalisation des prompts

La popup **Prompt** de la fiche affiche les prompts de la méthode choisie. En mode `staged`, elle liste chaque étape avec son prompt système et son prompt utilisateur en lecture seule, ainsi que le nombre exact de tokens de l'étape : ce sont les textes réellement envoyés ; aux étapes 2 et 3, le repère entre chevrons est remplacé à chaque appel par la compétence ou la mission extraite à l'étape 1. En mode `single`, elle montre directement les deux messages de l'appel unique, éditables, avec la répartition des tokens. **Enregistrer des prompts personnalisés** impose l'appel unique pour cette annonce, quelle que soit la méthode ; « Rétablir le prompt d'origine » revient à la méthode des paramètres. Les étapes ne sont pas éditables individuellement.

## Import

« Import par URL » ne demande qu'une URL HTTPS. Le scraping existant tente d'en extraire réellement les données ; en cas d'échec, la saisie manuelle permet une URL, l'intitulé, l'entreprise, la ville et le contrat facultatifs, et la description. Le site distant peut refuser l'extraction (anti-bot, JavaScript, authentification), auquel cas une saisie manuelle demeure nécessaire.

## Limites / validations restantes

Les tests utilisent une simulation de réponses Ollama. Des essais manuels sur deux annonces avec `qwen2.5:3b` ont montré une extraction fiable des faits, mais aucun benchmark multi-modèles ni corpus d'évaluation n'a été mené. Le jugement des compétences dépend de la taille du modèle.
