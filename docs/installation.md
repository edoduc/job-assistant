# Installation

1. Installer Git et Docker Desktop (conteneurs Linux). Python 3.12/3.13 et uv ne sont requis que pour le développement local.
2. Copier `.env.example` vers `.env` s'il est absent. Renseigner le mot de passe PostgreSQL et une clé OpenAI valide.
3. Copier les exemples de `profile`, `personal`, `llm` et `web_features` vers leurs fichiers actifs dans `config/` si nécessaire. Ne pas écraser une configuration personnelle.
4. Pour une installation existante, suivre [la sauvegarde et mise à jour](exploitation.md) avant de lancer les commandes.

```powershell
docker compose up -d --build
docker compose ps -a
```

Ouvrir http://127.0.0.1:8000. Le service migrate doit se terminer avec le code 0, les autres services doivent rester actifs. Les paramètres de modèles sont accessibles dans Paramètres. Le premier build du compilateur TeX Live peut prendre plusieurs minutes.

Pour arrêter :

```powershell
docker compose down
```

Ne pas utiliser `down -v` : cela supprimerait la base.
