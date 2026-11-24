# Correctif des sources Groupe SII et Naval Group

Ce correctif s'applique sur la suite de l'extension du LOT 6.2.

## Groupe SII

Le site publie des fiches sous deux formes :

- `/fr-FR/offers/ingenieur-ia-automatisation`
- `/fr-FR/offers/automobile-et-transport/ingenieur-ia-fh`

L'ancien extracteur reconnaissait seulement la première forme et remontait
`aucune fiche reconnue`. Les deux formes sont désormais prises en charge,
en excluant les URL sur des domaines tiers et les chemins inattendus.

## Naval Group

Le flux RSS Talentsoft peut contenir des liens relatifs ou des anciennes
URL `http://` vers le même portail. Ils sont désormais normalisés en
`https://dcns-recrute.talent-soft.com/offre-de-emploi/...`.

Une entrée mal formée est ignorée sans bloquer les autres. Si **toutes** les
entrées sont incorrectes, la collecte échoue explicitement : elle n'est pas
considérée comme un résultat vide réussi. Un lien externe n'est jamais suivi.

Les deux sources restent non exhaustives : l'absence d'une offre dans leur
résultat ne ferme pas une annonce déjà enregistrée.

## Installation et validation

Après copie des fichiers depuis le ZIP, depuis PowerShell :

```powershell
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
docker compose build app

docker compose run --rm app job-assistant collect --source groupe_sii --diagnostics --show-incompatible
docker compose run --rm app job-assistant collect --source naval_group --diagnostics --show-incompatible
```

Ne pas ajouter `--save` lors de ces tests. Les deux sources doivent être
`enabled: true` dans `config/sources.yaml` pour être interrogées.

Si Groupe SII retourne toujours `aucune fiche reconnue`, la page reçue par
Docker peut être différente de celle examinée sur le site public. Si Naval
Group échoue avec `aucune annonce valide`, relever les formes d'URL des liens
RSS pour adapter explicitement la liste des URL autorisées.
