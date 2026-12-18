# Développement

Python 3.12 ou 3.13, uv. Depuis la racine :

```powershell
uv sync --locked --extra dev
uv run ruff check src tests
uv run pytest -q
```

Les tests utilisent SQLite temporaire et des doubles des appels OpenAI et du compilateur. Les tests navigateur/LaTeX nécessitent leurs outils respectifs et sont ignorés lorsque ceux-ci ne sont pas disponibles. Docker/PostgreSQL doivent aussi être vérifiés avant publication.

Les migrations historiques ne doivent jamais être réécrites : créer une nouvelle révision pour chaque évolution du schéma. Les tests ne doivent ni lire le profil personnel ni appeler une API réelle. Voir [architecture](architecture.md).

Pour un changement de version, modifier pyproject.toml et actualiser uv.lock, puis tester avant commit/tag.

Le workflow `Secret scanning` exécute Gitleaks sur l’historique disponible. Ne jamais inclure les secrets, données personnelles ou exports dans les commits. Dependabot propose des mises à jour hebdomadaires. Les builds Docker utilisent les plages de dépendances déclarées dans `pyproject.toml`, tandis que `uv sync --locked` utilise les versions résolues du lockfile.
