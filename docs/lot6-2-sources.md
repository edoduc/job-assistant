# LOT 6.2 — Extension des sources (v0.7.2)

## Ce qui est opérationnel

- Connecteurs existants : **Greenhouse**, **Lever**.
- Nouveau connecteur **SmartRecruiters** : API publique de publications, pagination complète et détails pour les intitulés ciblés IA/ML. Filtres `country: FR` et `destination: PUBLIC` ; limites de pagination et de retries.
- **ALTEN** : identifiant SmartRecruiters `ALTEN` étayé par des offres publiées sur `jobs.smartrecruiters.com/ALTEN`. La source est fournie **désactivée** dans `config/sources.lot62.example.yaml` ; elle doit être ajoutée manuellement à ton `config/sources.yaml` existant. L'accès réseau à l'API ALTEN n'a pas été testé dans cet environnement : il faut une collecte de validation locale avant de considérer l'intégration opérationnelle.
- Onglet **Collectes** : tableau de 16 entreprises/plateformes, statut `PENDING` (identifiant ou autorisation inconnu), `READY` (intégration identifiée à configurer), `ACTIVE`, `DISABLED`, `ERROR` (dernière collecte en erreur).
- Page **Doublons** : suggestions si *entreprise + intitulé + localisation* coïncident entre sources différentes. Aucune fusion ni suppression ; les 5000 dernières annonces ouvertes au maximum sont examinées.

## Sources demandées

| Source | Statut initial | Commentaire |
|---|---|---|
| Air Liquide | PENDING | Portail et API à qualifier |
| Akkodis | PENDING | Portail et API à qualifier |
| ALTEN | READY | SmartRecruiters `ALTEN` |
| Apec | PENDING | Agrégateur : pas d'API publique validée |
| Capgemini | PENDING | Portail et API à qualifier |
| Dassault Aviation | PENDING | Portail et API à qualifier |
| Dassault Systèmes | PENDING | Portail et API à qualifier |
| France Travail | PENDING | API Offres d'emploi non exposée selon data.gouv.fr au 24 novembre 2026 |
| GE HealthCare | PENDING | Portail et API à qualifier |
| GE Vernova | PENDING | Portail et API à qualifier |
| Groupe SII | PENDING | Portail et API à qualifier |
| MBDA | PENDING | Portail et API à qualifier |
| Naval Group | PENDING | Portail et API à qualifier |
| Randstad Digital | PENDING | Portail et API à qualifier |
| Thales | PENDING | Portail et API à qualifier |
| Safran | PENDING | Portail et API à qualifier |

Le catalogue affiche **l'avancement de l'intégration**, pas une promesse de collecte immédiate pour les 16 sources. Il n'active pas de scraping non autorisé.

## Ajouter ALTEN sans perdre Mirakl

1. Copier seulement le bloc `- id: alten` de `config/sources.lot62.example.yaml` à la fin de la liste `sources:` de `config/sources.yaml`.
2. Laisser `enabled: false` pour vérifier l'installation.
3. Passer à `enabled: true` après validation des conditions d'utilisation et du résultat d'une collecte d'essai.
4. Exécuter `docker compose build app web scheduler` puis `docker compose run --rm app job-assistant collect --source alten --diagnostics --show-incompatible`.
5. Si la collecte est correcte, exécuter `docker compose run --rm app job-assistant collect --source alten --save --diagnostics` puis consulter les offres sur le web.

La liste est filtrée sur la France (`country: FR`). Les annonces dont l'intitulé ressemble à un métier IA/ML font l'objet d'une seconde requête de détail, afin d'enrichir leur description. Les autres sont conservées pour garder l'inventaire complet sans multiplier les requêtes. Une défaillance de pagination fait échouer la source, au lieu de marquer à tort des offres existantes comme fermées.

## Limites et contrôles

- Le connecteur n'a pas été testé en direct contre SmartRecruiters depuis le conteneur dans cet environnement ; les tests utilisent `httpx.MockTransport`.
- Le rapprochement intersources est une **suggestion**, pas une déduplication automatique : les offres restent indépendantes dans PostgreSQL.
- Certaines entreprises peuvent proposer plusieurs portails, filiales et sous-marques : l'intégration complète exigera des identifiants vérifiés individuellement.
- Apec et France Travail restent inactifs jusqu'à validation d'un accès utilisable et de ses conditions.
- Aucune migration PostgreSQL n'est nécessaire : la compatibilité du schéma `0004` est conservée.

## Références publiques consultées le 24 novembre 2026

- SmartRecruiters Posting API : https://developers.smartrecruiters.com/reference/v1listpostings
- SmartRecruiters détails : https://developers.smartrecruiters.com/reference/v1getposting
- Exemple d'annonce ALTEN : https://jobs.smartrecruiters.com/ALTEN/744000110408601-developpeur-full-stack-vue-js-php-laravel
- France Travail API Offres d'emploi : https://www.data.gouv.fr/dataservices/api-offres-demploi
