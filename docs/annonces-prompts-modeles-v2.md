# Refonte annonces — prompts éditables et modèles supplémentaires

## Migration

La révision Alembic `0008` ajoute la colonne nullable `job_offers.analysis_prompts`.
Ce JSON stocke les deux messages `system` et `user` spécifiques à une annonce,
sans modifier son payload brut de collecte ni les résultats des analyses antérieures.
Une sauvegarde du prompt ne déclenche pas d'analyse ; le bouton Analyser utilise
le prompt enregistré, ou le prompt construit automatiquement si aucun n'existe.
« Rétablir le prompt d'origine » supprime le remplacement enregistré.

## Analyse et prompts

Le comportement par défaut est décrit dans `analyse-pipeline-v3.md` : analyse en
plusieurs étapes, jugement par le modèle, sans vérification des citations. Le
prompt user du mode un seul appel contient la description de l'annonce, le JSON
complet de ses métadonnées collectées (dont les objets et listes imbriqués) et
les fiches du profil. Dans la fenêtre Prompt, chaque étape par défaut est
montrée avec ses messages system et user tels qu'envoyés ; en mode personnalisé,
les deux messages sont ceux de l'appel unique, pour la première tentative (une
tentative de récupération automatique peut avoir un contenu user réduit si elle
utilise le prompt par défaut).

La qualité des extractions dépend du modèle local et du contexte. Ces changements
ne garantissent pas qu'un modèle de 3 ou 4 milliards de paramètres remplisse
chaque champ ni juge correctement chaque compétence.

## Modèles

Le catalogue accepte également `gemma3:4b`, `llama3.2:3b` et `phi3:3.8b`.
Le nom affiché `llama3.2:3b` utilise le tag Ollama `llama3.2` (3B) à l'exécution.
Les anciens `config/llm.yaml` ne sont pas écrasés : les nouveaux paliers sont
ajoutés en mémoire et conservés lors du prochain enregistrement dans Paramètres.

## Ajout manuel

Les formulaires par URL et par texte acceptent une ville et un type de contrat
facultatifs. Les champs renseignés sont prioritaires et la ville apparaît dans
la liste dès l'enregistrement. Si absents, le LLM peut les retrouver.
