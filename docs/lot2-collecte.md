# LOT 2 — Collecte des offres : Greenhouse et Lever

## Fonctionnel

- La commande `job-assistant collect` interroge **uniquement** les boards explicitement configurés comme `enabled: true`.
- Une entreprise/board = une entrée dans `config/sources.yaml`. Les API ne permettent pas une recherche fédérée sur toutes les entreprises.
- Aucun accès LinkedIn/Indeed, aucun contournement de protection, aucune candidature.
- Aucune offre n'est enregistrée dans PostgreSQL : le LOT 3 implémentera la persistence.
- Le filtrage POC utilise une correspondance d'**intitulé** (métier + alias), puis un statut (`COMPATIBLE`, `REVIEW`, `INCOMPATIBLE`) sur les contraintes. Ce **n'est pas un score IA**.
- Les colonnes télétravail, contrat, pays et séniorité ne sont renseignées que si elles sont repérables dans les champs prévus. L'inférence est volontairement prudente : Paris seul ne prouve pas `FR`, ni une description générale « télétravail possible » ne prouve `REMOTE` ou `HYBRID`.

## Configuration d'un board

1. Trouver le **site carrières officiel** de l'entreprise ciblée.
2. Identifier son ATS et le token visible dans l'URL publique :
   - Greenhouse : `https://job-boards.greenhouse.io/BOARD_TOKEN` → `board_identifier: BOARD_TOKEN`
   - Lever global : `https://jobs.lever.co/SITE` → `board_identifier: SITE`, `region: global`
   - Lever UE : `https://jobs.eu.lever.co/SITE` → `board_identifier: SITE`, `region: eu`
3. Vérifier la légitimité, les conditions d'utilisation et les quotas applicables à la collecte personnelle.
4. Ajouter une entrée dans `config/sources.yaml`, avec un `id` unique et `enabled: true`.
5. Limiter le nombre de boards et respecter une cadence adaptée ; une exécution manuelle est prévue au LOT 2 (pas de scheduler horaire).

```yaml
sources:
  - id: entreprise_ia
    provider: greenhouse
    organization: Entreprise IA
    board_identifier: TOKEN_REEL
    enabled: true
    poll_interval_minutes: 60

  - id: entreprise_ml
    provider: lever
    organization: Entreprise ML
    board_identifier: SITE_REEL
    region: eu
    enabled: true
    poll_interval_minutes: 60
```

Le texte ci-dessus utilise **des exemples**, pas des identifiants de boards vérifiés. Ne pas activer les placeholders.

## Exécution Windows PowerShell

```powershell
docker compose build app
docker compose run --rm app job-assistant config check
docker compose run --rm app job-assistant collect
# Une seule source :
docker compose run --rm app job-assistant collect --source entreprise_ia
# Toutes les offres avec intitulé correspondant, même incompatibles :
docker compose run --rm app job-assistant collect --show-incompatible
# Export sur l'hôte dans ./data :
docker compose run --rm app job-assistant collect --output /data/jobs.csv
```

Le CSV `data/jobs.csv` contient les annonces filtrées du dernier lancement uniquement. Il s'ouvre dans Excel ou LibreOffice. Il est ignoré par Git.

## Gestion d'erreurs et limites

- Une source en échec ne bloque pas les autres. Code de sortie 1 si **toutes** les sources tentées échouent ; zéro si au moins une source a répondu.
- Les réponses 429/5xx donnent lieu à un nombre limité de tentatives et de délais. Les erreurs de parsing sont identifiées, sans imprimer de secrets.
- La pagination Lever est plafonnée à 2 000 offres par board pour éviter une boucle infinie ; si la limite est atteinte, la source entière est marquée en échec, sans résultats partiels.
- Pas de garantie d'exhaustivité. Aucune déduplication entre sources à ce stade (LOT 3).
- `published_at` Greenhouse reste vide : leur API liste une date de mise à jour, pas une date de publication originale. `createdAt` Lever est conservé comme date de création côté ATS, pas comme preuve d'une publication publique à cette date.
- Les URL sources sont transportées comme données, **jamais appelées** par la collecte. Les réponses API proviennent uniquement d'hôtes HTTPS prédéfinis.
- Un filtre peut manquer des offres si leur intitulé est différent ; ce sera l'objet des lots de matching sémantique.
- Ne pas lancer de collecte intensive. Les valeurs `poll_interval_minutes` sont documentaires au LOT 2 ; la planification effective est prévue au LOT 6.

## Vérifications et tests

```powershell
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
```

Les tests HTTP utilisent `httpx.MockTransport` : **aucune requête réseau** pendant pytest. Pour la validation de bout en bout, activer un board réellement disponible et lancer `collect` manuellement.
