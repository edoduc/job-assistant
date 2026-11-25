# LOT 8 — Analyse sémantique locale avec Ollama

## Principe

Le bouton **Analyser avec Ollama**, dans la fiche d'une annonce, enregistre une demande
PostgreSQL. Il ne contacte jamais directement Ollama depuis FastAPI. Le service
`llm-worker` récupère la demande, utilise le profil maître versionné, vérifie les
preuves citées et stocke un résultat. L'onglet Classement propose également **Analyser les 10 premières offres avec Ollama**.
Il ne traite qu'un lot limité par clic, en arrière-plan.
L'onglet Classement réutilise automatiquement
les scores LLM déjà disponibles, sans lancer d'analyses à la volée.

- Les critères objectifs de la recherche restent évalués par les règles précédentes.
- Une compétence n'est considérée *démontrée* que si le modèle cite un extrait
  retrouvé dans le profil maître. Les exigences doivent citer un extrait de l'annonce.
- Les compétences non prouvées sont **à vérifier**, pas déclarées absentes.
- Le score hybride conserve le score à règles et ajoute au plus 15 points pour des
  correspondances démontrées ; le modèle ne fixe pas lui-même le score.
- Cache à empreinte : offre, profil, recherche, modèle et version du prompt.
- Aucun envoi à des API cloud. Adresse Ollama restreinte aux hôtes locaux autorisés.

## Installation Windows / Docker

1. Installer Ollama sur Windows et télécharger un modèle assez léger pour la RTX 3050 4 Go :
   `ollama pull qwen2.5:3b` (modèle indicatif à tester localement).
2. Vérifier l'API depuis Windows : `ollama list` puis
   `Invoke-RestMethod http://localhost:11434/api/tags`.
3. Copier les fichiers du LOT 8, puis lancer les tests Python et Ruff.
4. Sauvegarder PostgreSQL : `.\scripts\backup-db.ps1`.
5. `docker compose build app web scheduler llm-worker`
6. `docker compose run --rm app job-assistant db upgrade` (version attendue : `0006`).
7. Définir éventuellement `OLLAMA_MODEL=qwen2.5:3b` dans `.env`.
8. `docker compose --profile llm up -d web llm-worker`
9. Ouvrir une offre puis **Analyser avec Ollama**.

Le worker utilise `http://host.docker.internal:11434` pour contacter l'Ollama
installé sur Windows. Si ce serveur n'est pas accessible depuis Docker, la tâche
est marquée FAILED, sans perte des annonces. Vérifier :
`docker compose logs --tail 100 llm-worker`.

Après un échec, utiliser le bouton **Réessayer l’analyse** sur la fiche.

## Confidentialité et exploitation

Les descriptions d'offres et données du profil sont envoyées uniquement au serveur
Ollama local configuré. Elles sont également conservées dans la file de travail
PostgreSQL sous forme d'instantanés pour permettre la traçabilité et conserver
une analyse cohérente pendant une modification du profil.

Le service `llm-worker` est **optionnel** et hors du profil Docker standard.
N'exécuter qu'une instance du service : il réarme au démarrage les tâches restées
RUNNING après une interruption. Les autres fonctions de Job Assistant continuent
sans ce service. Ne pas exposer l'API Ollama sur Internet.
