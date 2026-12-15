# Lettres de motivation et messages au recruteur

Depuis une annonce, utiliser **Générer la lettre de motivation**, ou le même bouton dans
la fenêtre du CV. Choisir une lettre PDF/LaTeX ou un message court, en français ou en
anglais américain. Le CV n'est pas obligatoire. S'il vient d'être généré dans cette page,
son contenu structuré est ajouté au contexte anonymisé (les retouches LaTeX manuelles ne
sont pas réinterprétées). Aucun document personnel n'est enregistré automatiquement en base.

La lettre suit cinq paragraphes et les templates A4 de référence (TeX Gyre Heros, comme le CV, marges de 25 mm).
Le LLM produit uniquement le corps structuré. Le rendu local ajoute l'objet, le destinataire
par défaut, les coordonnées et la signature à partir de la configuration personnelle du CV.
Le compilateur existant vérifie la conformité A4 sur une page, essaie une version compacte
puis, si nécessaire, une condensation rédactionnelle. En cas d'échec, le LaTeX reste éditable.
L'export PDF exige une compilation conforme. Un message court ne nécessite pas LaTeX et peut
être copié ou exporté en TXT. Dans la fenêtre de choix, une limite facultative de caractères
peut être saisie avant de sélectionner un message FR ou EN. Elle concerne le texte final,
espaces, sauts de ligne, salutations, signature et mobilité compris. Sans limite, aucune cible
fixe de mots n'est imposée. Le budget de sortie LLM reste indépendant de cette limite.
Un dépassement entraîne une tentative de reformulation, sans troncature ; si elle échoue,
une erreur explicite est renvoyée. Le compteur signale les dépassements après édition manuelle.
Les exemples privés ne sont pas inclus dans le dépôt.

Le téléchargement intégré au visionneur PDF utilise le même nom que l'export de l'application.
Le PDF est disponible via une URL locale à jeton aléatoire pendant une heure au maximum
(16 aperçus maximum en mémoire, sans écriture sur disque ni en base, cache HTTP désactivé).
Ces URL ne sont pas journalisées par le serveur web fourni. Après expiration ou redémarrage,
recompiler pour actualiser l'aperçu ; le bouton Enregistrer le PDF reste utilisable tant
que le PDF correspondant est disponible dans la page.

## Paramètres

L'onglet Paramètres contient un troisième groupe LLM, indépendant de l'analyse et du CV.
Les lettres et les messages utilisent la même configuration (`letter_model`,
`letter_reasoning_effort`, `letter_num_predict`, `letter_parameters` dans le YAML LLM).
Les configurations existantes restent compatibles : les paramètres absents héritent des
réglages partagés, avec un effort de raisonnement par défaut `medium`.

Les options `prompt_editor` et `token_counter` de `web_features.yaml` s'appliquent aux trois
tâches. Pour les documents, les gabarits système/utilisateur sont éditables ; la balise
`{{context}}` doit être conservée une seule fois. L'aperçu du premier appel présente le contexte
réel anonymisé. Les gabarits personnalisés sont enregistrés par annonce et par onglet dans
`sessionStorage`, sans écriture SQL. Les étapes de révision reçoivent leur contexte au moment
de l'appel. Les prompts d'analyse conservent leur mécanisme de sauvegarde existant.
Le comptage exact est réservé à Ollama et porte sur l'appel initial du format/langue choisi.
Les appels ultérieurs de révision ne sont pas inclus. Si le tokenizer est indisponible, aucun
nombre estimé n'est présenté comme exact.

## Mobilité

Il n'y a pas de champ dédié ni d'ajout automatique après génération. Si la présentation du
profil indique explicitement une région d'attache actuelle et une ouverture à la mobilité,
le prompt demande au modèle de la mentionner naturellement lorsque le poste est clairement
situé hors de cette région. Il ne l'infère pas si les informations manquent, sont ambiguës,
ou si le poste est à distance ou dans la même région. La déclaration est filtrée du prompt
d'analyse sémantique et n'affecte pas le matching. Les anciennes clés `mobility` d'un
`personal.yaml` existant sont acceptées pour compatibilité, mais ignorées.

## Installation

Reconstruire les images Python et le service `latex-compiler` (TeX Gyre Heros déjà disponible pour les CV).
La migration de la base de données n'est pas nécessaire. Les paramètres LLM sont lus en YAML ;
les workers doivent donc aussi être reconstruits avant d'enregistrer la nouvelle configuration.
