# Job Assistant — environnement de démonstration marketing

Cette démonstration utilise exactement le moteur et l'interface de Job Assistant.
Seules les configurations, les annonces et l'infrastructure de lancement sont
spécifiques à la démo. Le profil de **Camille Martin** et les entreprises, les
expériences, les réalisations et les annonces sont des exemples inventés. Les
noms peuvent coïncider fortuitement avec des personnes ou entreprises réelles.
Le téléphone est un numéro masqué (+33 6 XX XX XX XX) et le lien LinkedIn
utilise le domaine réservé `.invalid`. Aucun contact, portrait réel ou secret
n'est fourni.
Le CV utilise le pictogramme de profil natif. L'adresse e-mail est dans le
domaine réservé `example.com` et les URL d'annonces utilisent `.invalid`.

## Isolation et installation (PowerShell)

Prérequis : le worktree `job-assistant-demo` sur la branche `demo`, Docker Desktop,
et un modèle LLM utilisable (Ollama local ou fournisseur configuré). Extraire le
patch **uniquement dans le worktree demo**. Il ne faut ni copier les fichiers
personnels de `main`, ni utiliser le `compose.yaml` standard pour cette démo.
Les fichiers déjà créés dans `config/`, `data/` et `.env` à l'étape précédente
ne sont pas modifiés et ne seront pas montés par ce Compose.

```powershell
cd D:\Documents\Travail\job-assistant-demo
git branch --show-current
powershell -NoProfile -ExecutionPolicy Bypass -File .\demo\Initialize-Demo.ps1
```

Le script copie les six configurations et les références CV vers
`demo/runtime/config/` et crée `.env.demo` avec un mot de passe de base aléatoire.
Par défaut, il ne remplace jamais un fichier de démo existant. Les fichiers d'origine restent
inchangés et les données de démo modifiables sont exclues de Git et du contexte
de build Docker. La photo est volontairement absente : le template utilise son
pictogramme natif, sans risque de confusion avec une personne réelle.

Toutes les commandes Docker doivent indiquer le fichier autonome et le projet :

```powershell
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo build
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo up -d db
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo run --rm app job-assistant db upgrade
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo run --rm app python /demo/seed.py
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo up -d web llm-worker latex-compiler
```

Ouvrir http://localhost:8001. Le compte PostgreSQL et la base sont nommés
`jobassistant_demo`; le volume est `job-assistant-demo_demo_postgres_data`.
Aucun port PostgreSQL n'est publié. Le compilateur reste sans réseau. Les services
montent uniquement `demo/runtime/`, à l'exception des fichiers nécessaires au
script de démo. Le scheduler est absent, toutes les sources sont désactivées et
l'initialisation désactive l'automatisation. Ne pas importer de vraies annonces
pendant la démo. Ne pas ajouter de montage du répertoire personnel.

Le projet personnel reste indépendant sur son port habituel 8000, sous réserve
qu'aucune autre application n'occupe le port 8001. Les images de démo sont
construites à partir des mêmes Dockerfiles, dans leur propre projet Compose.

## Choisir les modèles et calculer les scores

Par défaut, les trois tâches utilisent `qwen2.5:3b` (Ollama), fenêtre 32 768,
limite de sortie 8 192. Il faut un serveur Ollama accessible depuis Docker et le
modèle installé (`ollama pull qwen2.5:3b` si nécessaire). Ce réglage local est un
point de départ sans appels payants ; choisir un modèle plus performant dans
**Paramètres** si nécessaire. Pour une vidéo, privilégier les modèles qui ont
produit des résultats satisfaisants lors de tes essais.

Pour utiliser OpenAI ou Hugging Face, renseigner uniquement les variables
`DEMO_OPENAI_API_KEY` ou `DEMO_HF_TOKEN` de `.env.demo`, jamais le YAML versionné.
Puis recréer les services et sélectionner les modèles pour les trois tâches :

```powershell
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo up -d --force-recreate web llm-worker
```

Le premier appel au script seed crée les annonces mais **aucun score simulé**.
La commande suivante enfile les analyses réelles avec les paramètres choisis
(les appels distants peuvent être facturés). Le worker les exécute en arrière-plan.

```powershell
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo run --rm app python /demo/seed.py --queue
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo logs --tail 50 llm-worker
```

Relancer `python /demo/seed.py` sans `--queue` via le service app affiche les
comptages success/pending/running/failed/unanalysed, sans ajouter de nouvelles
analyses. Le script est idempotent : pas de doublon et pas d'écrasement des
favoris, candidatures ou analyses existantes. Il recrée seulement une offre
fictive manquante. Avec `--queue`, les succès et analyses en cours sont conservés,
et les analyses en échec peuvent être relancées. La page de détail enfile aussi
une analyse si elle n'en possède aucune, comme dans l'application standard.
Les scores dépendent du modèle et du prompt ; aucun classement chiffré n'est
imposé. Dans le stack démo uniquement, une consigne système demande au LLM de
juger les offres fictives comme une simulation de candidature, sans pénaliser
leur caractère fictif. Pour recalculer une offre, utiliser Réanalyser dans l'UI.
Pour recalculer les 15 offres (y compris les succès), utiliser :

```powershell
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo run --rm app python /demo/seed.py --reanalyze
```

Cette commande conserve les précédents résultats jusqu'à leur remplacement par
un nouveau succès et ne remet pas en file les analyses déjà en cours. Les
comptages affichent l'état de la tentative la plus récente. Les nouveaux appels
LLM peuvent être facturés.

## Données de démonstration

- Camille Martin, responsable marketing digital, environ huit ans d'expérience.
- Trois expériences fictives, deux formations, trois projets, deux langues,
  quatre catégories de compétences et 21 compétences.
- Deux CV de référence FR et EN en JSON et LaTeX, chargés par le mécanisme existant.
- Quinze annonces fictives : acquisition, CRM, growth, analyse, marque,
  événementiel et quelques postes hors cible. Alto Commerce est la candidature
  de démonstration principale ; Lumera est déjà marquée comme postulée.
- L'interface affiche Profil, Annonces et Paramètres. Tableau de bord, Classement,
  Collectes, Doublons, Notifications, éditeur de prompts et compteur de tokens
  sont masqués pour la vidéo. La liste s'ouvre par défaut.

## Préparer l'enregistrement

Consulter `storyboard.md` pour le déroulé de 59 secondes. Faire un essai complet
avant de filmer : analyse d'Alto Commerce, génération du CV français, génération
de la lettre de motivation dans la même fenêtre. Les documents ne sont pas
persistés par la démo : les enregistrer éventuellement dans un dossier de démo
séparé et filmer les résultats lors de la génération. Conserver les temps
réels de calcul dans les rushes et les retirer au montage. Ne pas préfabriquer les
scores ni modifier les résultats pour les faire paraître meilleurs.

Utiliser une fenêtre de navigateur dédiée ou privée (pas d'onglets personnels,
d'auto-complétion, de favoris visibles ni de notifications). Capturer la fenêtre
du navigateur, pas le bureau entier. Ne pas montrer `.env.demo`, le terminal,
les chemins locaux, ni une boîte de téléchargement affichant le compte Windows.
Vérifier le rendu final image par image si nécessaire avant publication.

## Répéter ou arrêter la démo

Pour préparer le tournage de la V2, arrêter **web et llm-worker** afin qu'aucune
analyse ne puisse être créée ou terminée pendant la remise à zéro. Mettre à jour
les coordonnées fictives et les deux références LaTeX si le runtime existe déjà :

```powershell
$demo = @('--env-file', '.env.demo', '-f', 'compose.demo.yaml', '-p', 'job-assistant-demo')
docker compose @demo stop web llm-worker
powershell -NoProfile -ExecutionPolicy Bypass -File .\demo\Initialize-Demo.ps1 -RefreshDocuments
docker compose @demo build app web llm-worker
docker compose @demo run --rm app python /demo/seed.py --reset-alto
docker compose @demo up -d web llm-worker latex-compiler
```

La mise à jour des documents remplace explicitement le `personal.yaml` fictif
et les deux fichiers `.tex` de référence, uniquement dans `demo/runtime/config`.
Elle vérifie l'identité de démo et préserve le profil, les JSON de référence,
les modèles LLM et `.env.demo`. Le reset supprime **uniquement** les analyses
précédentes d'Alto Commerce, rétablit l'annonce active, non lue et non postulée,
et la place en tête du tri « Plus récentes ». Les 14 autres offres et analyses,
ainsi que la description et les métadonnées d'Alto, sont conservées. Aucun appel
LLM n'est effectué par le reset. Ne pas lancer `--queue` ou `--reanalyze` avant
le tournage. Ne pas ouvrir Alto avant d'enregistrer : sa première ouverture
lance automatiquement l'analyse réelle.

Le pointeur de démo (point turquoise, onde au clic, disparition après 1,8 s)
s'active automatiquement dans ce stack, y compris dans les boîtes de dialogue.
`Alt+Maj+P` le désactive ou le réactive pour l'onglet. L'interface interne du
visionneur PDF natif et les menus du navigateur ne sont pas contrôlables par
le script. Les aperçus demandent désormais au visionneur d'ouvrir la page 1 en
largeur via `#page=1&view=FitH`. Le respect exact de cette indication dépend du
navigateur ; si nécessaire, remonter en haut avant de faire défiler le document,
puis couper la remontée au montage. Dans OBS, faire un essai court et désactiver
la capture du curseur natif si une deuxième flèche se superpose au point turquoise.

### Mode de tournage V4

Le mode de tournage est activé par défaut dans `compose.demo.yaml`.
Il masque les noms des modèles, le raisonnement, les coûts, durées et tokens,
ainsi que les diagnostics, éditeurs de prompts et compteurs dans les pages
Profil, Annonces et les fenêtres de génération. Le scoring, les générations et
les modèles configurés restent inchangés. La page Paramètres reste accessible
pour configurer les modèles : ne pas la filmer, ni les données brutes ou les
outils de développement du navigateur. Ce masquage est une aide au tournage,
pas une mesure de sécurité des API.

Pour revenir à l'affichage technique habituel, ajouter `DEMO_RECORDING=0` à
`.env.demo`, puis recréer le service web avec `docker compose @demo up -d web`.
Remettre `DEMO_RECORDING=1` (ou retirer la variable) et recréer le web pour filmer.
Le pointeur de démo reste indépendant de cette option.

#### Défilement assisté

| Raccourci | Action |
|---|---|
| `L` (ou `Alt+Maj+↓`) | Descendre à vitesse constante ; appuyer de nouveau pour arrêter. |
| `J` (ou `Alt+Maj+↑`) | Remonter à vitesse constante ; appuyer de nouveau pour arrêter. |
| `K` (ou `Alt+Maj+Espace`) | Arrêt progressif. |
| `+` (ou `Alt+Maj+→`) | Accélérer de 30 px/s. |
| `-` (ou `Alt+Maj+←`) | Ralentir de 30 px/s. |
| `Alt+Maj+P` | Activer/désactiver le pointeur. |

Privilégier les touches seules (sans Alt ni Maj), après un clic dans une zone
vide de la page. Les raccourcis simples ne sont pas actifs pendant la saisie
dans un champ de formulaire.

Vitesse initiale : 180 pixels CSS/s (60 à 480 px/s), réinitialisée à chaque
navigation. Le mouvement accélère et ralentit progressivement. Un clic, la
molette, un changement de fenêtre ou l'ouverture d'une modale interrompent
le déplacement. Le défilement s'applique à la page ou à la boîte de dialogue
active, pas au contenu du visionneur PDF natif. Cliquer hors du PDF pour
retrouver les raccourcis de la page. Aucun indicateur ne recouvre la vidéo.
Enregistrer à 60 FPS dans OBS si la machine le permet, et contrôler qu'aucune
image n'est perdue.

#### Récupérer les PDF après le tournage

Les derniers PDF conformes de chaque offre (CV et lettre, dernière génération
ou recompilation réussie) sont automatiquement conservés dans le stockage de
session de l'onglet. Le code LaTeX non recompilé, les messages TXT, les prompts
et les métadonnées LLM ne sont pas sauvegardés par ce dispositif.

Après l'enregistrement, sur la liste des annonces ou la page Alto Commerce,
appuyer sur `D` (ou `Alt+Maj+D`) pour ouvrir **PDF du tournage**. Les boutons Afficher et
Télécharger permettent de récupérer les documents exacts sans appel LLM ni
recompilation. Sur une annonce, seuls ses PDF apparaissent ; sur la liste,
les PDF de toutes les offres de cet onglet sont disponibles. Le bouton Effacer
supprime uniquement les PDF affichés de cette bibliothèque, pas les téléchargements.

Conserver le même onglet et la même adresse (`http://localhost:8001`) jusqu'à
la récupération. Une actualisation ou une navigation dans cet onglet conserve
normalement les fichiers ; la fermeture de l'onglet met fin à la session.
Si le stockage du navigateur est indisponible ou saturé, le document ne peut
être conservé que sur sa page de génération : utiliser le bouton Enregistrer
le PDF avant de quitter cette page. Faire un essai avant le tournage. Avant
une nouvelle prise, vider la bibliothèque depuis la liste, hors enregistrement,
pour éviter de confondre les documents de deux prises.

#### Préparer une nouvelle prise

Après application du patch V4 dans le worktree demo, sans recopier de fichiers
personnels ni rafraîchir la configuration déjà installée :

```powershell
$demo = @('--env-file', '.env.demo', '-f', 'compose.demo.yaml', '-p', 'job-assistant-demo')
docker compose @demo stop web llm-worker
docker compose @demo build web
docker compose @demo run --rm app python /demo/seed.py --reset-alto
docker compose @demo up -d web llm-worker latex-compiler
```

Les 14 autres analyses restent intactes. Ne pas ouvrir Alto avant le tournage.

Arrêt normal (conserve les annonces et les scores) :

```powershell
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo down
```

Si tu souhaites repartir de zéro, après avoir vérifié le nom du projet, la
commande suivante supprime **uniquement le volume PostgreSQL du projet demo**
et perd ses analyses et statuts de candidature. Elle ne doit jamais être
adaptée au projet personnel.

```powershell
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo down -v
```

Relancer ensuite les commandes d'initialisation de la base, de seed et de
démarrage. Pour réinitialiser aussi les réglages modifiables, renommer (plutôt
que supprimer) `demo/runtime/config` puis relancer `Initialize-Demo.ps1` quand
les services sont arrêtés. Conserver `.env.demo` tant que le volume de base
existant est utilisé, car son mot de passe est celui de la base.

## Vérification

```powershell
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo config --quiet
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo ps
docker compose --env-file .env.demo -f compose.demo.yaml -p job-assistant-demo run --rm app python -m pytest -q /demo/tests
```

Les tests de démo utilisent une base SQLite temporaire et des réponses LLM
simulées. Les tests de compilation réelle sont ignorés dans l'image Python si
pdfLaTeX n'y est pas installé ; le service latex-compiler doit être vérifié par
une génération réelle dans l'interface. Ils n'utilisent ni la base de démo, ni
la base personnelle, ni des fournisseurs distants. La suite ordinaire du projet
reste inchangée.

Le worktree et la branche démo peuvent recevoir les mises à jour de `main` via
`git merge main`. Les données initiales sous `demo/fixtures/` sont versionnables ;
les secrets `.env.demo`, les résultats et les données modifiables sous
`demo/runtime/` doivent rester locaux. Avant tout push, vérifier les fichiers
suivis et l'historique du dépôt : cette démo n'assainit pas les anciens commits.
