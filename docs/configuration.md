# Configuration

Les fichiers actifs sont locaux ; copier les exemples uniquement en l'absence de fichier existant. À partir de la V3.0.1, `config/web_features.yaml` n'est plus suivi par Git : conserver le fichier local lors d'une mise à jour.

| Fichier | Usage |
|---|---|
| `.env` | `POSTGRES_PASSWORD`, `OPENAI_API_KEY`, `LLM_DEBUG` (0 par défaut) |
| `config/profile.yaml` | Profil professionnel maître, modifiable dans Profil |
| `config/personal.yaml` | Coordonnées, photo facultative, disponibilité, mention CV |
| `config/llm.yaml` | Modèle, effort de raisonnement, budget maximal de sortie et délai par tâche |
| `config/web_features.yaml` | Options de présentation et conservation |

Trois tâches indépendantes : `analysis`, `cv` (génération/import) et `letter` (lettre/message). Voir [llm.example.yaml](../config/llm.example.yaml). La page Paramètres enregistre ces réglages. Le budget de sortie OpenAI inclut le raisonnement. La clé reste dans .env, jamais dans le YAML.

Un ancien fichier V2 est lu en mémoire ; les réglages OpenAI sont préservés, les paramètres devenus inutiles sont ignorés et les anciens modèles non pris en charge sont remplacés par le modèle du catalogue par défaut. Enregistrer un réglage depuis Paramètres convertit le YAML entier au nouveau format. Après sauvegarde, supprimer les anciennes clés `tabs` et `token_counter` de `web_features.yaml` ; conserver les quatre options ci-dessous.

Options web :
- `prompt_editor` : consulter/modifier les prompts, indépendamment des instructions ponctuelles de génération.
- `llm_metadata` : afficher modèle, durée et statistiques réellement retournées (hors Paramètres).
- `document_storage` : sauvegarder les derniers documents par annonce/langue/type.
- `cv_attribution` : afficher une case modifiable dans l'aperçu du CV.

Les trois onglets sont fixes. Les anciennes options de navigation et de comptage préalable sont ignorées même si elles figurent encore dans le fichier actif. Redémarrer web après modification de la configuration web.

Variables avancées : `DATABASE_URL`, `PROFILE_CONFIG_PATH`, `PERSONAL_CONFIG_PATH`, `LLM_CONFIG_PATH`, `WEB_FEATURES_PATH`, `APPLICATION_DOCUMENTS_DIR`, `CV_COMPILER_MODE`, `CV_JOBS_DIR`. Compose les configure automatiquement lorsque nécessaire.
