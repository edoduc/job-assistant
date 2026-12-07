# Génération du CV personnalisé

Depuis la page d'une annonce analysée, le bouton **Générer le CV** produit un CV LaTeX d'une page A4, adapté à l'offre, en français ou en anglais. Le contenu professionnel est rédigé par le modèle LLM configuré ; les données personnelles restent locales ; le PDF est compilé dans un service isolé.

## Prérequis

1. Une **analyse réussie** de l'annonce (format « conseiller » : bouton visible seulement dans ce cas).
2. Un **profil professionnel** renseigné (`config/profile.yaml`).
3. Un fichier **`config/personal.yaml`** (voir ci-dessous).
4. Un **service de compilation** LaTeX (Docker recommandé).

## Données personnelles : `config/personal.yaml`

```powershell
Copy-Item config/personal.example.yaml config/personal.yaml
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

Ce fichier et `config/assets/` sont ignorés par Git. Les messages d'erreur ne reprennent jamais les valeurs saisies. Sans photo, le modèle affiche un pictogramme.

## Fonctionnement

```mermaid
flowchart LR
    A[Annonce + profil + analyse] --> B[Nettoyage des données privées]
    B --> C[LLM : contenu JSON]
    C --> D[Validation stricte + faits du profil]
    D --> E[Modèle LaTeX FR/EN]
    P[personal.yaml local] --> E
    E --> F[Compilation isolée]
    F --> G{1 page A4 ?}
    G -- non --> H[Réduction progressive]
    H --> F
    G -- oui --> I[Fenêtre : LaTeX + aperçu PDF]
```

1. **Contexte envoyé au modèle** : offre (titre, entreprise, lieu, contrat, description), profil professionnel et recommandations de l'analyse (missions, adéquation, titre de CV conseillé, points à valoriser). Le nom, l'e-mail, le téléphone, les URL, la photo et les loisirs ne sont **jamais** inclus : les valeurs de `personal.yaml`, ainsi que toute adresse e-mail, URL ou numéro détecté dans le texte libre, sont retirés ; si une donnée ne peut pas l'être, l'envoi est bloqué.
2. **Prompt dédié** : `CV_SYSTEM` (`src/job_assistant/cv/prompts.py`), indépendant du prompt d'analyse. Le modèle ne renvoie que du JSON conforme à `cv_content.schema.json`.
3. **Validation** : schéma strict (longueurs, nombre d'éléments, champs inconnus refusés), références `source_ref` vérifiées, absence de donnée personnelle dans la réponse. Une seule demande de correction est faite en cas d'échec.
4. **Faits du profil** : pour une entrée rattachée au profil, l'employeur, l'établissement et les dates viennent du profil (localisés), pas du modèle ; l'ordre est antéchronologique.
5. **Rendu LaTeX** déterministe : chaque valeur est échappée caractère par caractère (`\ { } % $ & # _ ^ ~`, typographie, caractères non pris en charge écartés), les liens sont limités à `https:`, `mailto:` et `tel:`. Le modèle ne peut injecter aucune commande LaTeX.
6. **Compilation et page A4** : voir ci-dessous.

## Tenir sur une page A4

Le contrôle porte sur le PDF produit : une seule page, format A4, aucune erreur LaTeX, bandeau sans débordement, aucune ligne trop large (≥ 4 pt). Sinon, la stratégie suivante est appliquée, étape par étape, en s'arrêtant à la première réussite :

1. abréger le bandeau (titre, sous-titre, contacts) ;
2. préréglages de mise en page compacts (densité 1 puis 2) ;
3. réductions déterministes cumulatives : retrait des projets, limitation des compétences, des puces, des détails de formation ;
4. en dernier recours, une demande de condensation au modèle (même contexte, contenu précédent fourni).

Les faits (employeurs, dates, diplômes) ne sont jamais modifiés. En cas d'échec final, le LaTeX reste modifiable mais l'export PDF est désactivé. L'historique des étapes figure dans les détails de compilation.

## Fenêtre de résultat

- Zone **LaTeX** modifiable et **aperçu PDF** côte à côte.
- **Recompiler** : compile exactement le code affiché.
- **Enregistrer le LaTeX** : fichier `.tex` ; **LaTeX + photo (ZIP)** : archive compilable ailleurs.
- **Enregistrer le PDF** : disponible seulement si le PDF correspond au LaTeX affiché et respecte une page A4 ; après toute modification, il faut recompiler. Le PDF exporté est donc toujours celui du dernier LaTeX édité.
- **Fermer** : une confirmation est demandée si des modifications ne sont pas enregistrées. Le CV n'est pas stocké par l'application.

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

Le service est dans le profil Compose `cv` (image TeX Live volumineuse, environ 1 Go) :

```powershell
mkdir data/cv-jobs -Force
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
- `src/job_assistant/cv/cv_content.schema.json` : schéma du contenu renvoyé par le modèle.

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

`tests/test_cv_*.py` couvrent l'échappement, le rendu, la confidentialité, la génération (LLM simulé), la stratégie de réduction, la compilation (pdfLaTeX simulé, service par dossiers) et les routes. Les tests de compilation réelle sont ignorés si `pdflatex` n'est pas installé.
