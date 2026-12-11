# Refonte annonces — prompts éditables et modèles supplémentaires

## Migration

La révision Alembic `0008` ajoute la colonne nullable `job_offers.analysis_prompts`.
Ce JSON stocke les deux messages `system` et `user` spécifiques à une annonce,
sans modifier son payload brut de collecte ni les résultats des analyses antérieures.
Une sauvegarde du prompt ne déclenche pas d'analyse ; le bouton Analyser utilise
le prompt enregistré, ou le prompt construit automatiquement si aucun n'existe.
« Rétablir le prompt d'origine » supprime le remplacement enregistré.

## Analyse et prompts

Le comportement par défaut est décrit dans `analyse-pipeline-v3.md` : un seul appel,
jugement par le modèle, sans vérification des citations. Le prompt utilisateur contient
le profil et l'offre dans des balises (`<profil_candidat>`, `<offre_emploi>`), sans le
JSON des métadonnées collectées. Dans la fenêtre Prompt, les deux messages system et
user sont montrés tels qu'envoyés, pour la première tentative (une tentative de
récupération automatique préfixe le message user d'une demande de réponse plus courte).

La qualité des extractions dépend du modèle local et du contexte. Ces changements
ne garantissent pas qu'un modèle de 3 ou 4 milliards de paramètres remplisse
chaque champ ni juge correctement chaque compétence.

Le prompt intégré est versionné (`v7-concise-calibrated-advisor`) et le schéma de sortie
(`analysis-v2-confidence-offer-facts`) l'est séparément. La clé de cache inclut
ces versions et les prompts personnalisés effectifs : un changement de prompt
ne réutilise donc pas une ancienne analyse. Le résultat conserve aussi le modèle,
les versions, le statut de validation, la date, la durée et les nombres d'appels
et de réparations. Des empreintes SHA-256 du prompt effectif, du profil, de l'offre
et de la recherche permettent la traçabilité sans dupliquer ces textes dans les
métadonnées.

Les compatibilités technique et avec les aspirations ont chacune leur score et
leur niveau de confiance. Les champs structurés fiables de l'offre priment sur
l'extraction LLM, notamment pour le contrat, le télétravail, le salaire et la
date de publication.

## Modèles

Le catalogue accepte également `gemma3:4b`, `llama3.2:3b` et `phi3:3.8b`.
Le nom affiché `llama3.2:3b` utilise le tag Ollama `llama3.2` (3B) à l'exécution.
Les anciens `config/llm.yaml` ne sont pas écrasés : les nouveaux paliers sont
ajoutés en mémoire et conservés lors du prochain enregistrement dans Paramètres.

## Ajout manuel

Les formulaires par URL et par texte acceptent une ville et un type de contrat
facultatifs. Les champs renseignés sont prioritaires et la ville apparaît dans
la liste dès l'enregistrement. Si absents, le LLM peut les retrouver.
