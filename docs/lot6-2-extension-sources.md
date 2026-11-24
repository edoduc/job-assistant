# Complément LOT 6.2 : sources de recrutement vérifiables

## Ce qui est livré

- Correction SmartRecruiters : `country=fr`, non `country=FR`.
- **Akkodis** : flux RSS public Talentsoft, pays France (liste incrémentale).
- **Dassault Aviation** : flux RSS public Talentsoft (tous pays, ne pas supposer FR).
- **Safran** : extraction HTML de liens d'offres sur la première page publique France (aperçu non exhaustif, description réduite au titre).
- Catalogue de 16 demandes inchangé. Le statut `READY` signifie « intégration implémentée à tester », **pas** « collecte réelle réussie ».

Sources officielles vérifiées dans un navigateur (pas testées depuis Docker dans l'environnement de livraison) :

- https://talentsoft.akka-technologies.com/handlers/offerRss.ashx?Rss_Country=79&lcid=1036
- https://dassault-aviation-cand.talent-soft.com/handlers/offerRss.ashx?LCID=1036
- https://www.safran-group.com/fr/offres?countries%5B0%5D=1002-france

## Limites et sécurité

Les flux RSS et la page Safran ne sont **pas des inventaires complets**. Ces sources sont marquées `partial_sources` pendant la collecte et la persistance ignore toute disparition apparente (`POSSIBLY_CLOSED`). Les annonces obtenues restent dédupliquées par identifiant externe.

En cas de structure RSS/HTML inattendue ou de lien RSS vers un autre domaine, le connecteur échoue plutôt que de considérer une page d'erreur comme une liste vide valide.

Aucune collecte automatique n'est activée par cette livraison ; aucun fichier `.env`, `config/sources.yaml` ou profil personnel n'est modifié.

## Activation progressive

Copier un seul bloc depuis `config/sources.extension.example.yaml` dans la liste `sources:` existante. Positionner `enabled: true` **pour le test** puis lancer :

```powershell
uv run pytest -q
uv run ruff check src tests
uv run ruff format --check src tests

docker compose build app web scheduler
docker compose run --rm app job-assistant collect --source akkodis --diagnostics --show-incompatible
# Recommencer pour dassault_aviation puis safran.
```

Aucune donnée PostgreSQL n'est enregistrée sans `--save`.

Vérifier la quantité, les URLs, les titres et la description. Une annonce non pertinente reste visible dans le diagnostic, mais peut être écartée par le filtre métier.

## Sources restant à intégrer

Air Liquide, Apec, Capgemini, Dassault Systèmes, France Travail, GE HealthCare, GE Vernova, Groupe SII, MBDA, Naval Group, Randstad Digital, Thales (12 sources). Pour chacune, il faudra confirmer un endpoint stable, l'exhaustivité et les conditions d'accès avant d'activer une collecte automatique. Les portails carrière ne garantissent pas la disponibilité d'une API publique.
