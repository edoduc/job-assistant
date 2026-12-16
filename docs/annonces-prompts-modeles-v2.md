# Annonces, prompts et modèles — note historique

Ce fichier a accompagné une ancienne refonte de l'interface des annonces. Les comportements et réglages ont évolué depuis. Son chemin est conservé pour ne pas casser les liens existants ; les instructions opérationnelles sont désormais centralisées dans les guides suivants :

- [Guide utilisateur](guide-utilisateur.md#4-annonces) : import, données brutes, corrections, scores, suivi de candidature et suppression.
- [Pipeline d'analyse courant](analyse-pipeline-v3.md) : prompts, schéma, preuves, validation et traçabilité.
- [Configuration](configuration.md) : trois réglages LLM indépendants, options d'affichage et compatibilité des anciens YAML.
- [Installation](installation.md) et [Exploitation](exploitation.md) : migrations cumulatives et sauvegardes.

Ne pas exécuter une ancienne procédure de migration isolément : `job-assistant db upgrade` applique les révisions nécessaires jusqu'au schéma livré. Les anciennes versions détaillées de ce document restent consultables dans l'historique Git si elles ont été versionnées.
