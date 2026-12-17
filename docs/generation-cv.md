# Génération du CV personnalisé

[Documentation](README.md) · [Guide utilisateur](guide-utilisateur.md)

Depuis la page d'une annonce analysée, le bouton **Générer le CV** produit un CV LaTeX adapté à l'offre, en français ou en anglais. Le LLM ne renvoie que les choix éditoriaux ; les faits fixes sont assemblés depuis `profile.yaml` et `personal.yaml`. Les coordonnées et la photo sont injectées localement, et le PDF est compilé dans un service isolé. Si un modèle distant est choisi, le contexte professionnel filtré lui est transmis.


Dans la fenêtre de choix de la langue, le champ facultatif **Instructions complémentaires**
(4 000 caractères maximum) permet de préciser les préférences éditoriales pour cette candidature.
Le texte est envoyé au modèle et repris lors des corrections, réductions et enrichissements,
sans déroger aux faits du profil ni à la conformité A4. Ne pas y saisir de coordonnées ou de liens.
Ces instructions sont proposées par défaut lors de la génération d'une lettre depuis le CV et
peuvent être modifiées ou supprimées. Si la conservation est activée, elles accompagnent le dernier
CV conforme par langue ; sinon elles restent dans la page courante.

## Mention facultative de Job Assistant

Active `cv_attribution: true` dans `config/web_features.yaml` puis redémarre le
service web. Par défaut (`false` ou paramètre absent), l'option n'est pas proposée.
Après génération, coche **Mention Job Assistant** dans la rangée des boutons de la
fenêtre d'aperçu. Le nouveau CV est initialement sans mention. La case reflète
également l'état d'un CV conservé lorsqu'il est rouvert. Cocher ou décocher déclenche
une recompilation locale automatique, sans appel LLM ni modification des autres
fragments LaTeX. En cas d'échec ou de dépassement d'une page A4, l'aperçu et le code
précédents sont conservés. Si le stockage est actif, seule une version conforme
remplace le document enregistré. La désactivation globale ne modifie pas les anciens CV.

Par défaut, le texte est neutre. Il peut être personnalisé dans `config/personal.yaml`
(sans modifier les autres champs) :

```yaml
cv_attribution:
  fr: "CV personnalisé avec Job Assistant"
  en: "Resume tailored with Job Assistant"
  url: "https://github.com/edoduc/job-assistant"
```

Les utilisateurs qui ont effectivement développé le projet peuvent préciser leur rôle
par exemple avec « Projet IA développé par mes soins ». Les CV conservés gardent leur
mention dans leur source LaTeX ; ils restent modifiables et recompilables. Les anciens
CV et les lettres de motivation ne sont pas modifiés automatiquement.

## Prérequis

1. Une **analyse réussie** de l'annonce (format « conseiller » : bouton visible seulement dans ce cas).
2. Un **profil professionnel** renseigné (`config/profile.yaml`).
3. Un fichier **`config/personal.yaml`** (voir ci-dessous).
4. Un **service de compilation** LaTeX (Docker recommandé).

## Données personnelles : `config/personal.yaml`

```powershell
if (-not (Test-Path config/personal.yaml)) {
    Copy-Item config/personal.example.yaml config/personal.yaml
}
```

| Champ | Rôle |
| --- | --- |
| `name` | Nom affiché dans le bandeau |
| `photo_path` | Image **JPEG** (`.jpg`, 5 Mo max), relative au dossier `config/` (ex. `assets/photo.jpg`) |
| `contact.phone_display` / `phone_uri` | Téléphone affiché et lien `tel:+33…` |
| `contact.email` | Adresse e-mail (lien `mailto:`) |
| `contact.location.fr` / `en` | Localisation selon la langue du CV |
| `contact.linkedin` / `github` | URL `https://` et libellé |
| `interests.fr` / `en` | Centres d'intérêt (8 maximum, 40 caractères chacun) |

Il n'y a pas de réglage dédié à la mobilité. Pour que le CV l'évoque, indiquer dans la
présentation du profil une région d'attache actuelle et une ouverture explicite à la
mobilité. Le prompt compare cette déclaration à la localisation de l'offre et demande de la
mentionner si le poste est clairement hors de cette région. Il ne l'infère pas si la région
ou l'ouverture manque, si la localisation est ambiguë ou si le poste est à distance. La
déclaration est exclue du prompt d'analyse sémantique et n'affecte pas le score. Les
anciennes clés `mobility` de `personal.yaml` sont acceptées pour compatibilité, mais ignorées.

Ce fichier et `config/assets/` sont ignorés par Git. Les messages d'erreur ne reprennent jamais les valeurs saisies. Sans photo, le modèle affiche un pictogramme.

## Base généraliste de rédaction (FR/EN)

Le dossier local facultatif `config/cv_examples/` peut contenir des références éditoriales FR et EN :

- `cv_generaliste_fr.tex` et `cv_generaliste_en.tex` : documents originaux, conservés intégralement (ils contiennent des coordonnées personnelles). Ils ne sont jamais ouverts par le code de génération ni envoyés au modèle. Pour les compiler manuellement, placer une copie locale de la photo `photo.jpg` à côté du fichier, ou utiliser le pictogramme de secours.
- `cv_generaliste_fr.json` et `cv_generaliste_en.json` : projection éditoriale de ces documents, sans identité, coordonnées, liens, photo ou LaTeX. Ces fichiers seuls sont utilisés comme base de rédaction ; ils ne sont pas un modèle de sortie imposé.

Le dossier est ignoré par Git et exclu du contexte de build Docker ; il est accessible au service `web` via le montage existant de `config/`. Le chemin est résolu relativement au dossier de `PERSONAL_CONFIG_PATH` (par défaut `config/personal.yaml`). Si les fichiers manquent, sont illisibles, ou si les références des expériences ne correspondent pas au parcours actif, la génération fonctionne sans exemple. Pour les modifications ultérieures des exemples, mettre à jour aussi la projection JSON : aucune conversion LaTeX automatique n'est exécutée.

Le profil professionnel actif reste la seule source factuelle. Le modèle reçoit la base correspondant à la langue, le profil complet, l'offre et son analyse, puis adapte uniquement les choix éditoriaux. Les compétences et qualités de l'exemple sont rapprochées des libellés exacts du profil et les projets absents en sont retirés. Les intitulés anglais validés des expériences sont injectés localement, sans ajout de mention de statut. Les réalisations à préserver sont définies par expérience dans `cv_highlights`; leurs traductions explicites se placent dans `cv_highlights_en`, dans le même ordre. En l'absence de traduction, l'ancien texte source reste utilisé pour préserver les profils existants. Les résumés courts de formation issus des exemples sont utilisés uniquement si l'empreinte des données de formation courantes correspond à celle enregistrée ; sinon le code reprend le profil actuel. Les dates restent calculées depuis le profil. Ne pas modifier artificiellement les empreintes pour forcer un ancien résumé après modification du profil.

Le nombre de projets (jusqu'à trois), de catégories de compétences (environ six à huit) et la longueur du profil sont des objectifs éditoriaux, pas des motifs de rejet en cas de réponse plus courte. Le schéma conserve des bornes de sécurité et les validations de provenance, de confidentialité, de références obligatoires et des réalisations protégées. Une puce regroupée est admise lorsqu'elle conserve le passage protégé (avec les variantes de genre approuvées, ponctuation et espaces tolérés). Il ne s'agit pas d'une validation sémantique exhaustive. La priorité éditoriale est distincte de l'obligation de conserver une expérience ; la compaction peut donc réduire une expérience obligatoire sans la supprimer. Le profil est justifié, sans retrait de première ligne, dans les deux templates.

Dans `generation_metadata`, `generalist_reference_used` permet de vérifier que la base a été chargée, et `generalist_reference_fingerprint` identifie la projection utilisée. En mode `LLM_DEBUG=1`, `filtered_context.generalist_cv_reference` contient le contexte nettoyé effectivement envoyé au modèle.

## Fonctionnement

```mermaid
flowchart LR
    A[Annonce + profil + analyse] --> B[Nettoyage des données privées]
    B --> C[LLM : sélection et rédaction JSON]
    C --> D[Validation des références et faits]
    D --> E[Assemblage des faits fixes par le code]
    E --> F[Modèle LaTeX FR/EN]
    P[personal.yaml local] --> E
    F --> G[Compilation isolée]
    G --> H{1 page A4 ?}
    H -- non --> I[Réduction sans couper les textes]
    I --> F
    H -- oui --> K{Espace libre important ?}
    K -- non --> J[Fenêtre : LaTeX + aperçu PDF]
    K -- oui --> L[Une tentative éditoriale plus dense]
    L --> M{Version conforme et plus remplie ?}
    M -- oui --> J
    M -- non --> J
```

1. **Contexte envoyé au modèle** : offre, profil professionnel, base généraliste si disponible et recommandations de l'analyse. Les faits structurés déjà présents sur l'offre (entreprise, localisation, contrat, télétravail, salaire, publication) priment sur l'extraction LLM. Une référence extraite n'est affichée que si elle figure dans le texte de l'annonce. Le code vise à exclure le nom, l'e-mail, le téléphone, les URL, la photo et les loisirs de ce contexte : les valeurs de `personal.yaml`, ainsi que toute adresse e-mail, URL ou numéro détecté dans le texte libre, sont retirés ; si une donnée détectée ne peut pas l'être, l'envoi est bloqué. Cette protection ne garantit pas une anonymisation exhaustive du parcours.
2. **Prompt dédié** : `CV_SYSTEM` (`src/job_assistant/cv/prompts.py`), indépendant de l'analyse d'offre. Le modèle reçoit le profil professionnel et renvoie seulement titre, sous-titre, profil, références d'expériences/projets, bullets, regroupements de compétences et qualités (`CvGeneration`). Il ne génère ni dates, entreprises, formations, langues, certifications, coordonnées ou mise en page.
3. **Validation** : schéma strict, IDs de références vérifiés, expériences obligatoires requises, justification interne pour toute mission transverse facultative, compétences limitées à la taxonomie et aux entrées du profil, faits protégés, doublons et données personnelles contrôlés. Une seule demande de correction est faite en cas d'échec.
4. **Assemblage fixe** : le code ajoute les intitulés sans ajout de statut, entreprises, dates, formations bilingues, langues/certifications et niveaux de compétences déclarés. Les périodes d'expérience sont calculées depuis le profil ; les formations affichent les années et respectent leur statut explicite. Les expériences obligatoires et leurs `cv_highlights` ne peuvent être supprimés par la compaction. Les IDs de profil sont stables ; les références de secours servent seulement aux anciens profils sans ID.
5. **Rendu LaTeX** déterministe : chaque valeur est échappée caractère par caractère (`\ { } % $ & # _ ^ ~`, typographie). Les caractères de contrôle non imprimables sont écartés ; un caractère imprimable non pris en charge interrompt le rendu avec une erreur explicite (HTTP 422), sans amputer silencieusement le texte. Les liens sont limités à `https:`, `mailto:` et `tel:`. Le modèle ne peut injecter aucune commande LaTeX. « Autres projets sur GitHub » est un lien local configuré, jamais transmis au modèle.
6. **Compilation et page A4** : voir ci-dessous.

## Tenir sur une page A4

Le contrôle porte sur le PDF produit : une seule page, format A4, aucune erreur LaTeX, bandeau sans débordement, aucun débordement horizontal ou vertical significatif (≥ 4 pt). Les intitulés et dates d'expériences/formations utilisent des colonnes distinctes pour éviter leur chevauchement. Sinon, la stratégie suivante est appliquée, étape par étape, en s'arrêtant à la première réussite :

1. préréglages de mise en page compacts (densité 1 puis 2) ;
2. réductions déterministes cumulatives des éléments facultatifs complets et des bullets non protégés, selon leur priorité ;
3. en dernier recours, une demande de condensation éditoriale au modèle (même contexte et contenu éditorial précédent).

Les faits (employeurs, dates, diplômes, certifications, résultats source) ne sont jamais modifiés ou coupés. Aucun titre, contact, mot, phrase ou description de formation n'est tronqué. Si la mise en page déborde, le code réduit des éléments éditoriaux complets ; si une page lisible n'est toujours pas possible, le LaTeX reste modifiable, un avertissement est affiché et l'export PDF conforme est désactivé. L'historique des étapes et débordements figure dans les détails de compilation.

Quand la première compilation tient sur une page A4 mais laisse un espace vertical important, une seule nouvelle rédaction éditoriale peut développer le profil et les éléments pertinents. Le modèle ne reçoit que le contenu éditorial précédent ; formations, langues, certifications et autres faits fixes restent assemblés par le code. La nouvelle version n'est conservée que si elle reste conforme et réduit l'espace libre. En cas d'échec, de débordement ou d'absence d'amélioration, le CV initial est restauré. L'espace vertical mesuré figure dans les métadonnées et les détails de compilation.

## Fenêtre de résultat

- Zone **LaTeX** modifiable et **aperçu PDF** côte à côte.
- **Recompiler** : compile exactement le code affiché.
- **Enregistrer le LaTeX** : fichier `.tex` ; **LaTeX + photo (ZIP)** : archive compilable ailleurs.
- **Enregistrer le PDF** : disponible seulement si le PDF correspond au LaTeX affiché et respecte une page A4 ; après toute modification, il faut recompiler. Le PDF exporté est donc toujours celui du dernier LaTeX édité.
- **Fermer** : une confirmation est demandée si des modifications ne sont pas enregistrées. Si `document_storage: true`, le dernier CV conforme est conservé localement (voir `documents-candidature.md`).

Le téléchargement intégré au visionneur PDF utilise le même nom que l'export de l'application.
Les noms de fichiers suivent la forme `CV_Prenom_Nom_Entreprise_ja.pdf` (extensions `.tex` et `.zip` pour les autres exports). Les noms sont normalisés ; les versions FR/EN peuvent avoir le même nom lors du téléchargement. L’aperçu demande au visionneur natif `#page=1&view=FitH` (première page, ajustement horizontal), sans garantie de prise en charge par tous les navigateurs.

Le PDF est disponible via une URL locale à jeton aléatoire pendant une heure au maximum
(16 aperçus maximum en mémoire, pour le mécanisme d’aperçu lui-même, sans écriture sur disque ni en base, cache HTTP désactivé).
Ces URL ne sont pas journalisées par le serveur web fourni. Après expiration ou redémarrage,
rouvrir le document conservé si disponible, sinon recompiler pour actualiser l'aperçu ; le bouton Enregistrer le PDF reste utilisable tant
que le PDF correspondant est disponible dans la page.

## Traçabilité

La réponse de génération inclut `generation_metadata` : modèle, versions du prompt et du schéma, analyse source, date et durée, nombre d'appels LLM/de réparations/de compilations, empreintes SHA-256 du profil professionnel, de l'offre et de l'analyse après filtrage, validations et raisons des sélections facultatives. En mode `LLM_DEBUG=1`, les traces distinguent JSON éditorial, contenu assemblé, réductions et compilation ; elles ne contiennent ni clés API ni données personnelles détectées. Si la conservation est activée, le dernier CV conforme et ses métadonnées de génération (hors trace de debug) sont conservés dans le stockage local privé.

## Service de compilation (Docker)

La compilation exécute du code TeX issu d'un texte éditable : elle est isolée dans un conteneur dédié (`latex-compiler`).

| Mesure | Détail |
| --- | --- |
| Réseau | `network_mode: none` |
| Système de fichiers | lecture seule, `/tmp` en `tmpfs` |
| Privilèges | utilisateur non root, `cap_drop: ALL`, `no-new-privileges` |
| Ressources | 1 Go de mémoire, 128 processus, délai de 45 s par passe |
| Secrets | aucun (ni `.env`, ni base de données, ni jeton) |
| TeX | `-no-shell-escape`, `openin_any=p`, `openout_any=p`, environnement épuré, deux passes |
| Échange | dossier `data/cv-jobs` (`in/` puis `out/`), supprimé après usage |

Le service est dans le profil Compose `cv` (image TeX Live volumineuse) :

```powershell
New-Item -ItemType Directory -Force data/cv-jobs | Out-Null
docker compose build web latex-compiler
docker compose --profile cv up -d web latex-compiler
```

Le service web reçoit `CV_COMPILER_MODE=service`, `CV_JOBS_DIR=/jobs` et `PERSONAL_CONFIG_PATH=/app/config/personal.yaml`. Sans service actif, la génération s'arrête avec un message clair et le LaTeX reste disponible.

### Compilation locale (déconseillée)

Pour un poste disposant de TeX Live, avec `CV_COMPILER_MODE=local` **et** `CV_ALLOW_LOCAL_COMPILE=1` : pdfLaTeX est lancé sans shell, dans un dossier temporaire privé, avec environnement épuré, délais et (sous Linux) limites système. Ce mode n'offre pas l'isolation réseau et fichiers du conteneur.

## Paquets LaTeX requis

`inputenc`, `fontenc` (T1), `babel`, `tgheros`, `geometry`, `microtype`, `graphicx`, `xcolor`, `tikz`, `enumitem`, `fontawesome5`, `tabularx`, `hyperref`.

## Modèles et schéma

- `src/job_assistant/cv/templates/cv_template_fr.tex` et `cv_template_en.tex` : modèles à marqueurs `%%CV:NOM%%` (une ligne par marqueur).
- `src/job_assistant/cv/cv_content.schema.json` : schéma éditorial renvoyé par le modèle (`CvGeneration`) ; les objets complets de rendu (`CvContent`) sont assemblés en code.

Modifier la mise en page = modifier les modèles (conserver les marqueurs) ; un test vérifie la cohérence marqueurs/fragments.

## Dépannage

| Message | Piste |
| --- | --- |
| « Fichier personnel introuvable » | Créer `config/personal.yaml` |
| « Le service de compilation LaTeX ne répond pas » | `docker compose --profile cv up -d latex-compiler` |
| « Compilateur LaTeX non configuré » | Définir `CV_COMPILER_MODE=service` pour le service web |
| « Une donnée personnelle n'a pas pu être retirée » | Retirer la donnée des champs libres du profil ou de l'annonce |
| CV sur plusieurs pages malgré la réduction | Raccourcir le profil, ou éditer le LaTeX puis recompiler |
| Modèle LLM trop faible (JSON invalide) | Choisir un modèle plus capable dans les paramètres LLM |

## Tests

Les tests `tests/test_cv_*.py` et `tests/test_saved_documents.py` couvrent l'échappement, le rendu, la confidentialité, la génération (LLM simulé), la stratégie de réduction, la compilation (pdfLaTeX simulé, service par dossiers) et les routes. Les tests de compilation réelle sont ignorés si `pdflatex` n'est pas installé.

Les tests `tests/test_candidate_document_domains.py` exercent aussi les générations bilingues avec des profils marketing et commerce fictifs, sans dépendre des données personnelles locales ni d’un fournisseur réel.
