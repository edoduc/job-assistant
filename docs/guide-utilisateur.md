# Guide utilisateur

[Documentation](README.md) · [Installation](installation.md)

Accéder à `http://127.0.0.1:8000`. Les onglets disponibles dépendent de `web_features.yaml` ; voir [Configuration](configuration.md).

## 1. Profil

Renseigner la présentation professionnelle et les aspirations, les expériences, formations, projets, langues, compétences, qualités et liens. Les sections se déplient et se replient ; le crayon ouvre un éditeur, le plus ajoute un élément et la corbeille supprime après confirmation. Les compétences sont regroupées par catégorie et ordonnées alphabétiquement ; les commandes d'ajout permettent aussi de créer des catégories. Les changements validés sont écrits dans `config/profile.yaml`, seule source du profil actif.

Pour le CV, préciser les traductions validées des formations et projets, les expériences indispensables, les réalisations à préserver et les priorités éditoriales. Les coordonnées, la photo et les loisirs proviennent d'un fichier séparé, `personal.yaml`. Voir [Configuration du profil](configuration.md) et [Génération du CV](generation-cv.md).

### Importer un CV existant

Choisir un fichier PDF ou DOCX (6 Mio maximum) et lancer **Analyser le CV**. Le texte est extrait localement et le LLM configuré pour le CV propose des entrées. Relire, corriger et sélectionner les propositions avant de valider leur ajout. Les doublons possibles et entrées invalides sont signalés. Le fichier importé et son texte ne sont pas conservés durablement ; seuls les éléments validés sont inscrits dans le profil. Le filtrage de confidentialité est appliqué avant l’appel ; pour un fournisseur distant, `personal.yaml` est nécessaire et le contenu professionnel filtré est néanmoins transmis.

## 2. Paramètres

Choisir indépendamment les modèles et réglages pour **Analyse des offres**, **Génération et import CV**, **Lettres de motivation et messages**. Les modèles locaux doivent être installés ; les fournisseurs distants exigent leurs clés API. Le contexte, le budget de sortie et les délais influencent qualité, temps et coûts. Enregistrer chaque formulaire concerné. Voir [Configuration](configuration.md#modèles-et-réglages-par-tâche).

## 3. Tableau de bord et Collectes

Le tableau de bord résume l'état des annonces et collectes. Dans Collectes, consulter les sources, résultats, erreurs et progression ; déclencher une collecte manuelle ou activer la planification. Le service `scheduler` doit tourner même pour les demandes manuelles. Les offres collectées sont filtrées par intitulés ciblés ; les résultats ne couvrent pas nécessairement toutes les offres d'une entreprise. Voir [Sources et import](sources-et-import.md).

## 4. Annonces

### Ajouter et retrouver une offre

Dans **Ajouter une annonce**, saisir une URL HTTPS puis **Importer depuis l'URL et analyser**. Si le site est inaccessible, utiliser la saisie manuelle avec URL officielle et description (80 à 30 000 caractères), et renseigner titre, entreprise et ville lorsqu'ils sont connus. L'import volontaire contourne le filtre d'intitulés et demande une analyse après enregistrement.

La liste présente l'étoile de favori, l'intitulé, l'entreprise, le lieu, l'expérience, le contrat, le télétravail, les deux scores, la date de première lecture (**Lu**) et le statut de candidature (**Post.**). Les valeurs inconnues sont indiquées par un tiret, distinct d'une valeur nulle connue (par exemple zéro jour de télétravail).

Filtrer par intitulé, entreprise, lieu, contrat ou télétravail ; afficher les favoris ou les annonces rejetées ; trier par récence, score compétences, score aspirations ou statut postulée. La pagination propose 10, 25, 50 ou 100 offres. L'étoile bascule le favori sans recharger la page.

### Consulter et analyser

La première ouverture d’une annonce non rejetée sans analyse ni tentative existante déclenche automatiquement une demande. Le worker LLM traite la tâche ; l'interface suit son état. Les ouvertures suivantes réutilisent le dernier résultat réussi. Le bouton **Réanalyser** permet de demander une nouvelle analyse individuelle ; un échec ne remplace pas le dernier résultat réussi.

Le résultat est rédigé en français, même pour une offre étrangère :

- missions et technologies explicitement demandées ;
- compatibilité technique (compétences démontrées, transférables, manquantes ou à confirmer) ;
- adéquation aux aspirations (intérêt, réserves, perspectives) ;
- informations complémentaires utiles ;
- recommandation, niveau de confiance et arguments pour/contre.

Les scores compétences et aspirations sont indépendants, de 0 à 100. Dans la liste, un score ≥ 80 est vert et un score inférieur à 60 est rouge. Un score absent n'est pas zéro. Il s'agit d'estimations qualitatives, pas de probabilités d'embauche : vérifier les exigences bloquantes et l'offre d'origine.

### Vérifier ou corriger les données

Le bouton **Données brutes** distingue les six champs utilisés par l'application du snapshot de la source ; il permet de copier le brut disponible. Les anciens enregistrements ou connecteurs sans brut individuel l'indiquent explicitement. Le crayon de modification permet de corriger intitulé, entreprise, lieu, expérience, contrat et télétravail ; une correction est prioritaire sur les extractions futures. L'édition ne relance pas automatiquement une analyse payante. Consulter **Voir l'annonce originale** pour vérifier les informations ou candidater.

Si l'éditeur de prompts est actif, le bouton à côté de la tâche permet de consulter et modifier les prompts ; les changements d'analyse sont propres à l'annonce. Le compteur d'entrée, lorsqu'il est actif, utilise le tokenizer Ollama, et n'est pas estimé pour les fournisseurs distants. Voir [Analyse IA](analyse-pipeline-v3.md) et [Configuration](configuration.md#options-de-linterface).

### Préparer et suivre la candidature

1. Sur une annonce analysée, utiliser **Générer le CV**, choisir français ou anglais, relire et recompiler si nécessaire ; exporter le PDF conforme. Voir [CV](generation-cv.md).
2. Utiliser **Générer la lettre de motivation** sur la fiche ou dans la fenêtre CV ; choisir lettre PDF/LaTeX ou message court, puis la langue. Un CV n'est pas obligatoire. Voir [Lettres et messages](generation-lettres.md).
3. Avec `document_storage: true`, retrouver les dernières versions dans **Documents de candidature**. Les rouvrir ou télécharger ne relance pas le LLM. Voir [Documents](documents-candidature.md).
4. Après avoir envoyé effectivement la candidature à l'extérieur de Job Assistant, cliquer sur la coche près de **Retour aux annonces**. La coche verte de la colonne Post. indique l'état et la date ; cliquer à nouveau dans la fiche pour annuler le marquage. La génération d'un document ne marque pas automatiquement l'offre comme postulée.

### Rejeter ou supprimer

**Rejeter** écarte l'offre de la liste active tout en conservant les informations, analyses et documents. Le filtre Annonces rejetées permet de la restaurer. **Supprimer définitivement** efface l'annonce et les données associées (dont les documents conservés) après confirmation ; une collecte future peut alors réimporter cette offre. Ne pas confondre rejet et statut postulée.

## 5. Doublons, classement et notifications

**Doublons** présente des rapprochements possibles sans fusion automatique. **Classement** applique des règles déterministes (intitulé, pays, contrat, télétravail, compétences, expérience) à une recherche sélectionnée ; ce score est distinct des deux scores LLM. L'interface de classement possède déjà une commande d'analyse des dix premières offres ; elle est distincte d'une réanalyse générale des résultats existants. **Notifications** affiche les alertes pour les nouvelles offres pertinentes ; elles ne constituent pas une candidature ou un envoi d'e-mail automatique.

## 6. Aller plus loin

Les commandes CLI de collecte, classement et diagnostic sont décrites dans [Sources et import](sources-et-import.md) et [Exploitation](exploitation.md). Pour limiter les informations techniques affichées, régler `llm_metadata: false` ; pour conserver les documents, activer `document_storage`. Ces options sont indépendantes.

### Personnalisation ponctuelle des candidatures

Avant de choisir la langue du CV, de la lettre ou du message au recruteur, indique éventuellement
des instructions complémentaires. Les instructions du CV sont proposées dans la lettre ou le message
lorsqu'ils sont générés depuis son aperçu. Depuis l'annonce, les préférences du format déjà généré
sont reprises en priorité. Modifier ou vider le champ avant la génération ne change pas le profil.
Voir [Génération du CV](generation-cv.md) et [Lettres et messages](generation-lettres.md).
