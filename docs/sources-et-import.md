# Sources d’offres et import

[Documentation](README.md) · [Guide utilisateur](guide-utilisateur.md)

## Principes

Une source configurée est collectée via son connecteur ; les offres sont normalisées, filtrées par intitulé cible puis éventuellement enregistrées en base. La compatibilité (expérience, contrat, télétravail, pays) est évaluée séparément. Les annonces explicitement ajoutées par l’utilisateur sont conservées même lorsqu’elles ne correspondent pas aux intitulés de recherche.

Le stockage sépare le snapshot source du payload `JobOffer` canonique. Les API
Greenhouse, Lever et SmartRecruiters gardent leur JSON, Talentsoft le flux XML RSS original (dédupliqué entre ses annonces) ;
les imports URL conservent le corps HTML ou le JSON de l'API reconnue, et la saisie
manuelle les champs fournis. En-têtes et secrets sont masqués. Les portails qui ne
fournissent pas de réponse brute individualisée sont marqués comme indisponibles ;
leurs champs reconstruits ne sont pas présentés comme une réponse brute. Les anciennes
annonces sans snapshot restent également indiquées comme indisponibles.

## Connecteurs

| Famille | Utilisation | Limites |
| --- | --- | --- |
| Greenhouse | API de publication d’offres d’une entreprise | Nécessite un identifiant de board valide |
| Lever | Flux de postes Lever | Région et identifiant à configurer |
| SmartRecruiters | API des offres, pagination et détails | Vérifier le code entreprise et le pays ; certaines annonces requièrent des détails complémentaires |
| Talentsoft RSS | Flux publics de certaines entreprises, notamment Akkodis, Dassault Aviation et Naval Group | RSS **partiel** ; des annonces peuvent manquer |
| Portails publics | Extraction de pages spécifiques (ex. Groupe SII, GE Vernova) | Couverture limitée, structure HTML changeante |
| Safran | Tentative via portail public | Peut renvoyer HTTP 403 ; garder désactivé si l’accès est refusé |

Le catalogue d’entreprises est un **inventaire**, pas une garantie que chaque entreprise dispose d’un connecteur fonctionnel. Utiliser les états et historiques de l’onglet **Collectes**, puis tester chaque source dans Docker avant d’activer l’automatisation.

## Tester une source sans écriture

```powershell
docker compose run --rm app job-assistant collect --source ID_SOURCE --diagnostics --show-incompatible
```

Remplacer `ID_SOURCE` par l’identifiant d’une source configurée et activée. L’absence de `--save` garantit qu’aucune annonce n’est enregistrée par cette commande. Les sources non exhaustives ne doivent pas être utilisées pour conclure automatiquement à la fermeture d’offres absentes du flux.

## Import volontaire

Dans l’onglet **Annonces**, fournir l’URL HTTPS d’une fiche. Le module d’import tente, selon l’URL, les API publiques reconnues (Greenhouse, Lever, SmartRecruiters), les données `JobPosting` / JSON-LD, puis les éléments HTML accessibles. Les requêtes sont soumises à des restrictions d’URL et de destinations réseau pour prévenir les accès aux ressources internes.

Si la page exige JavaScript, refuse l’accès ou ne fournit pas de description exploitable, utiliser la **saisie assistée** : URL, titre, entreprise et description copiée depuis le navigateur. Une URL déjà importée est dédupliquée. Le texte et le lien d’origine restent disponibles pour la synthèse et le classement. L’import enregistre l’offre et demande une analyse asynchrone ; le worker doit tourner. L’outil n’exécute pas un navigateur complet et ne contourne pas les protections des sites.

## Nettoyage des annonces hors cible déjà enregistrées

Les anciennes offres peuvent précéder la règle de stockage ciblé. Une commande les recense sans suppression :

```powershell
docker compose run --rm app job-assistant jobs prune-off-target
```

Après sauvegarde et examen des données (suivis, notifications, documents associés), `--apply` permet la suppression effective. Les offres importées volontairement sont protégées de ce nettoyage. Attention : cette commande CLI n’emprunte pas la route web de suppression des documents locaux ; elle peut donc laisser des fichiers orphelins dans `data/application-documents/`. Préférer la suppression individuelle depuis la fiche pour conserver la cohérence.

## Commandes de consultation

```powershell
# Collecter et enregistrer les offres ciblées
docker compose run --rm app job-assistant collect --save
# Lister les offres et les collectes
docker compose run --rm app job-assistant jobs list --limit 30
docker compose run --rm app job-assistant runs list --limit 20
# Classer par règles, en précisant la recherche active
docker compose run --rm app job-assistant jobs rank --search ID_RECHERCHE --limit 30
```

Voir `job-assistant collect --help` et `job-assistant jobs --help` pour les options. Les commandes de collecte peuvent contacter des sites réels ; les tests unitaires utilisent des réponses simulées.
