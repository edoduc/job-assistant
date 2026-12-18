# Architecture

## Services

- `db` : PostgreSQL, volume nommé persistant.
- `migrate` : commande Alembic ponctuelle avant le démarrage de web et du worker.
- `web` : FastAPI/Jinja2, interface, profil, import volontaire, génération et suivi.
- `llm-worker` : file durable des analyses individuelles, une à la fois, reprise après redémarrage.
- `latex-compiler` : compilation PDF via répertoire d'échange, sans réseau ni secrets.

## Modules

`domain` contient les modèles métier ; `ingestion` l'import URL et l'extraction de faits ; `persistence` les offres, analyses, métadonnées et le profil ; `semantic` les prompts, paramètres et l'API OpenAI ; `cv` et `cover_letter` la génération/validation et le rendu LaTeX ; `web` les routes et l'interface.

Le profil maître et les paramètres sont en YAML. PostgreSQL conserve les annonces, leurs états, les données sources et les analyses. Les documents facultatifs sont enregistrés dans `data/application-documents/`. Les anciennes migrations sont conservées pour mettre à niveau les installations existantes.

## Flux

L'import crée ou retrouve une annonce puis demande son analyse ; le worker prend une demande et persiste le résultat. Le navigateur interroge le statut. Le CV, la lettre et le message utilisent le profil, l'offre, le résultat et les instructions ponctuelles. Les documents sont générés sous forme structurée ; les coordonnées sont réinjectées localement. Le LaTeX est éditable avant compilation et export.

## Sécurité

Boucle locale uniquement, contrôle CSRF et hôtes autorisés, fichiers locaux privés, validation des URL publiques et des données reçues. Le filtrage des données personnelles précède les appels OpenAI (stockage désactivé côté requête), sans garantie d'anonymisation complète. Le compilateur PDF conserve son isolation Docker.
