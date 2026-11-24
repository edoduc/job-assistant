# Import manuel renforcé — correctif avant LOT 6.3

## Pourquoi

Le HTML de certaines pages d'annonces ne contient aucune description directement lisible. L'ancien import ne reconnaissait pas toujours les scripts JSON-LD lorsque l'attribut `type` n'était pas le premier attribut de la balise `<script>`. Il n'y avait pas non plus de moyen de fournir manuellement le contenu d'une annonce lorsque le site bloquait les requêtes automatiques.

## Modes d'import

1. **URL seule**, dans l'onglet « Annonces ». L'application valide une URL HTTPS publique, puis tente :
   - l'API de publication officielle pour les liens dont la structure est reconnue sur **SmartRecruiters**, **Greenhouse** et **Lever** ;
   - l'analyse du HTML et des scripts `JobPosting` JSON-LD, puis les métadonnées et le texte visible.
2. **Saisie de secours**, dans la section repliable sur la même page. Renseigner l'URL d'origine, le titre, l'entreprise, éventuellement la localisation, et coller **au moins 80 caractères** de description réelle. Ce mode **n'envoie pas de requête HTTP à la page de l'offre**. L'URL est toutefois validée pour exclure les destinations privées.

Les annonces ajoutées dans ces deux modes sont enregistrées sous la source `manual`, dédupliquées par URL d'origine et conservées même lorsqu'elles ne correspondent pas au filtre automatique des intitulés. La description originale peut rester consultable sur le site via le lien d'origine ; la fiche locale montre une synthèse et l'analyse actuelle à règles. Le matching LLM viendra ultérieurement.

## Limites et confidentialité

- Les sites protégés par CAPTCHA, authentification ou mécanismes anti-bot ne sont pas contournés ; utiliser la saisie de secours.
- Les pages qui exécutent tout leur contenu en JavaScript peuvent ne pas contenir de `JobPosting` ou de description exploitable côté serveur. L'import n'exécute **pas** JavaScript et ne lance **pas** de navigateur automatisé.
- Les intégrations d'API sont limitées aux schémas d'URL pris en charge et aux domaines officiels fixes. Aucune API nécessitant une clé ou des droits de recruteur n'est interrogée.
- Un import incomplet est refusé au lieu de créer une fiche fictive.
- En cas de réimport de la même URL, l'annonce déjà enregistrée est réutilisée, sans écraser les notes ou suivis.
- Le contenu collé est enregistré localement dans la base PostgreSQL ; éviter d'y coller des informations confidentielles étrangères à l'annonce.

## Installation et validation

```powershell
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
docker compose build app web scheduler
docker compose --profile automation up -d --no-deps --force-recreate web scheduler
```

Pas de nouvelle migration de base de données. Tester depuis `http://127.0.0.1:8000/jobs` une annonce avec JSON-LD, puis une annonce importée par copie du texte, puis le réimport de cette dernière pour vérifier l'absence de doublon.
