# Développement

Python 3.12 ou 3.13, uv. Depuis la racine :

```powershell
uv sync --extra dev
uv run ruff check src tests
uv run pytest -q
```

Les tests utilisent SQLite temporaire et des doubles des appels OpenAI et du compilateur. Les tests navigateur/LaTeX nécessitent leurs outils respectifs et sont ignorés lorsque ceux-ci ne sont pas disponibles. Docker/PostgreSQL doivent aussi être vérifiés avant publication.

Les migrations historiques ne doivent jamais être réécrites : créer une nouvelle révision pour chaque évolution du schéma. Les tests ne doivent ni lire le profil personnel ni appeler une API réelle. Voir [architecture](architecture.md).

Pour un changement de version, modifier pyproject.toml et actualiser uv.lock, puis tester avant commit/tag.
