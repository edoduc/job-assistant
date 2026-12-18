# Historique des versions / Changelog

Principaux jalons du projet ; les [releases GitHub](https://github.com/edoduc/job-assistant/releases) et les tags conservent l'historique détaillé.

## 3.0.1 — Préparation de la publication

- README FR/EN, présentation de la démonstration existante, diagrammes d'architecture et documentation de sécurité.
- Licence MIT pour le code et la documentation originaux ; métadonnées du projet mises à jour.
- Scan de secrets dans la CI, permissions de workflow en lecture seule et configuration Dependabot.
- Import HTTPS : connexion aux adresses IP publiques effectivement validées, conservation de l'identité TLS du domaine, plafonnement des réponses des API ATS pendant leur lecture.
- Configuration web active sortie du suivi Git ; le fichier d'exemple reste versionné. Les réglages locaux existants doivent être conservés.
- Pas de nouvelle fonctionnalité métier ni de migration de données.

## 3.0.0 — Recentrage du produit

- Profil, import volontaire, analyse individuelle, documents et suivi des candidatures conservés.
- Suppression de la collecte automatique, des notifications, du classement et du tableau de bord.
- Intégration OpenAI conservée ; retrait des anciens fournisseurs et du comptage préalable de tokens.
- Simplification des services Docker et migration PostgreSQL 0012 ; sauvegarde V2 requise avant mise à niveau.

## 2.0.0 — Stabilisation du parcours complet

- Personnalisation des CV, lettres et messages, instructions ponctuelles et contexte réutilisable.
- Aperçu LaTeX/PDF, conservation facultative, suivi des candidatures et configuration des modèles.
- Documentation bilingue et démonstration fonctionnelle.

## 1.x — Construction progressive

- Collecte et extraction, persistance PostgreSQL, profil candidat, interface web, analyse LLM et génération de documents.
- Itérations sur les prompts, la confidentialité, l'expérience utilisateur et les tests.

Les versions historiques restent disponibles pour consultation, mais la V3 constitue la ligne maintenue du projet.
