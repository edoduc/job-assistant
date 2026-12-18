# Sécurité et confidentialité

## Périmètre et limites

Job Assistant est une application locale mono-utilisateur, sans compte utilisateur ni authentification. Docker Compose publie uniquement le port web sur `127.0.0.1:8000` et n'expose aucun port PostgreSQL. L'interface contrôle les hôtes et les requêtes de modification disposent d'un jeton CSRF. Ces protections ne remplacent pas une authentification : ne pas partager le port, ne pas installer l'application en service public et ne pas accorder l'accès à des utilisateurs non fiables.

## Données et flux

| Données | Emplacement / destinataire |
| --- | --- |
| Secrets | `.env` local, variables d'environnement nécessaires aux services web/worker |
| Profil et coordonnées | YAML locaux dans `config/`, et versions du profil en base |
| Annonces, sources, analyses et suivi | PostgreSQL, volume nommé |
| Documents générés | Aperçus temporaires ; conservation optionnelle dans `data/application-documents/` ; téléchargements sur l'hôte |
| Compilation | Répertoire partagé `data/cv-jobs/` ; demandes et résultats temporaires supprimés après traitement normal, nettoyage périodique des demandes abandonnées |
| Traitements IA | Appels HTTPS à OpenAI avec contexte professionnel et instructions ; filtrage des coordonnées, mais anonymisation non garantie |

Les coordonnées du candidat sont réinjectées localement dans les documents. Le filtrage des champs libres est une mesure de réduction des données, pas une garantie qu'aucune donnée personnelle ne sera transmise. Éviter les secrets, coordonnées et éléments confidentiels dans le profil, les instructions libres et les annonces. Les importations de CV transmettent du texte filtré, pas simplement un fichier à conserver sur le service distant. Les requêtes OpenAI utilisent `store=False` ; cela ne garantit pas une absence de rétention côté fournisseur. Consulter les conditions et paramètres de son compte API.

Les documents et sauvegardes locales ne sont pas chiffrés par l'application ; protéger le poste, le compte utilisateur et le stockage. Désactiver les traces détaillées (`LLM_DEBUG=0`) hors diagnostic ; ne jamais publier les traces contenant des données professionnelles.

## Import et génération

- Import HTTPS sur port 443, sans identifiants URL, redirection automatique ni proxy d'environnement. Les adresses DNS non publiques sont refusées ; la connexion utilise une adresse IP validée avec vérification TLS du domaine d'origine (SNI/Host). Les réponses HTML et JSON des API ATS sont plafonnées à 1 Mo pendant leur lecture. Cela réduit le risque SSRF, sans remplacer la segmentation réseau sur un poste sensible.
- Les contenus des annonces et les réponses IA sont non fiables : filtrage, validation structurée et relecture humaine. Ne pas exécuter des instructions présentes dans une annonce ou partager des informations confidentielles sur cette seule base.
- Le compilateur Docker utilise un utilisateur non privilégié, sans réseau, sans secret, sans capacités Linux et avec limites de ressources et système de fichiers en lecture seule (hors dossier d'échange et espace temporaire). La compilation locale facultative nécessite une autorisation explicite et ne bénéficie pas de cette isolation.

## Dépendances et développement

La CI exécute Pytest, Ruff et Gitleaks sur les références Git disponibles. Le scan de secrets masque les valeurs et ne remplace pas l'inspection des données personnelles ou des médias. Dependabot propose des mises à jour pour uv, Docker, Docker Compose et GitHub Actions. Examiner et tester les mises à jour avant fusion ; activer également Secret Scanning, Push Protection et le signalement privé des vulnérabilités sur GitHub.

Pour vérifier les dépendances résolues par uv depuis un environnement connecté :

```powershell
uv export --locked --no-dev --no-emit-project --no-hashes -o requirements-audit.txt
uvx pip-audit -r requirements-audit.txt
Remove-Item requirements-audit.txt
```

Cela audite le jeu de dépendances exporté, pas les paquets système du conteneur TeX Live ni une image Docker déjà construite. Voir [SECURITY.md](../SECURITY.md) pour les signalements privés.
