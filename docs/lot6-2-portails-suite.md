# Extension supplémentaire du LOT 6.2 — SII, GE Vernova et Naval Group (expérimental)

## Nouvelles sources de prévisualisation

- **Groupe SII** : page publique `https://sii-group.com/fr-FR/join-us`, avec fiches `/fr-FR/offers/...`.
- **GE Vernova** : page publique `https://careers.gevernova.com/fr/postes`, avec fiches `/fr/<titre>/job/R...`.
- **Naval Group** : flux RSS Talentsoft `https://dcns-recrute.talent-soft.com/handlers/offerRss.ashx?LCID=1036`. Son endpoint répond en XML, mais contenu et couverture restent à vérifier localement.

Ces URLs ont été retrouvées dans les pages publiques indexées. **Aucune exécution HTTP
réelle des connecteurs n'a pu être réalisée dans l'environnement de fabrication**.
Les connecteurs et leur parsing ont été vérifiés uniquement par des tests HTTP simulés.
Ils sont donc désactivés dans le fichier d'exemple.

## Garanties et limites

- Pages limitées à deux par source : résultats **non exhaustifs** ; une offre absente n'est **jamais** marquée fermée.
- Vérification du domaine HTTPS avant lecture d'une fiche et identifiants stables extraits de l'URL.
- Les descriptions détaillées ne sont chargées que pour les titres liés à l'IA/Data.
- Les offres mondiales GE Vernova ne sont **jamais** artificiellement étiquetées `FR` ; localisation inconnue si absence de preuve.
- Une erreur HTTP (notamment 403) ou une structure HTML inattendue marque la source en erreur ; pas de succès avec une liste vide.
- Safran **reste désactivé** après son HTTP 403 confirmé par le test utilisateur.

## Activation pour test local uniquement

Ajouter le bloc souhaité depuis `config/sources.portails.example.yaml` dans
`config/sources.yaml` sans écraser les sources existantes, puis passer uniquement
la source à tester à `enabled: true` :

```powershell
uv run pytest -q
uv run ruff check src tests
uv run ruff format --check src tests
docker compose build app
docker compose run --rm app job-assistant collect --source groupe_sii --diagnostics --show-incompatible
docker compose run --rm app job-assistant collect --source ge_vernova --diagnostics --show-incompatible
docker compose run --rm app job-assistant collect --source naval_group --diagnostics --show-incompatible
```

Ces commandes n'écrivent pas dans PostgreSQL (`--save` absent). Si une source renvoie
403 ou zéro annonce reconnu, la laisser `enabled: false` en attendant une source
publiquement exploitable et autorisée. Les deux pages ne couvrent **pas** forcément
l'ensemble des offres françaises ; ne pas activer automatiquement avant validation
locale de la qualité des titres et descriptions.

## Sources encore non opérationnelles

Air Liquide, Apec, Capgemini, Dassault Systèmes, France Travail, GE HealthCare,
MBDA, Randstad Digital, Thales. Aucun connecteur n'est prétendu
fonctionnel pour ces neuf sources. Safran est également désactivé suite au 403.
