# Refonte annonces — prompts éditables et modèles supplémentaires

## Migration

La révision Alembic `0008` ajoute la colonne nullable `job_offers.analysis_prompts`.
Ce JSON stocke les deux messages `system` et `user` spécifiques à une annonce,
sans modifier son payload brut de collecte ni les résultats des analyses antérieures.
Une sauvegarde du prompt ne déclenche pas d'analyse ; le bouton Analyser utilise
le prompt enregistré, ou le prompt construit automatiquement si aucun n'existe.
« Rétablir le prompt d'origine » supprime le remplacement enregistré.

## Diagnostic des offres

Le prompt user contient maintenant, outre la description de l'annonce, le JSON
complet de ses métadonnées collectées (dont les objets/listes imbriqués), et les
fiches du profil. Les citations peuvent être vérifiées dans toutes ces données,
ainsi que dans les expériences du profil pour l'adéquation aux aspirations.
Le schéma JSON de la réponse est visible en lecture seule dans la fenêtre Prompt.
Les messages system et user sont affichés tels qu'envoyés à Ollama pour la
première tentative (une tentative de récupération automatique peut avoir un
contenu user réduit si elle utilise le prompt par défaut).

La qualité des extractions dépend du modèle local et du contexte. Ces changements
ne garantissent pas qu'un modèle de 3 ou 4 milliards de paramètres remplisse
chaque champ. Une valeur sans preuve reste inconnue.

## Modèles

Le catalogue accepte également `gemma3:4b`, `llama3.2:3b` et `phi3:3.8b`.
Le nom affiché `llama3.2:3b` utilise le tag Ollama `llama3.2` (3B) à l'exécution.
Les anciens `config/llm.yaml` ne sont pas écrasés : les nouveaux paliers sont
ajoutés en mémoire et conservés lors du prochain enregistrement dans Paramètres.

## Ajout manuel

Les formulaires par URL et par texte acceptent une ville et un type de contrat
facultatifs. Les champs renseignés sont prioritaires et la ville apparaît dans
la liste dès l'enregistrement. Si absents, le LLM peut les retrouver.
