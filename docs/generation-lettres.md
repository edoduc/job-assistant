# Lettres de motivation et messages au recruteur

[Documentation](README.md) · [Guide utilisateur](guide-utilisateur.md)

Depuis une annonce, utiliser **Générer la lettre de motivation**, ou le même bouton dans
la fenêtre du CV. Choisir une lettre PDF/LaTeX ou un message court, en français ou en
anglais américain. Le CV n'est pas obligatoire. S'il vient d'être généré ou rouvert dans cette page,
son contenu structuré est ajouté au contexte anonymisé. Sinon, avec `document_storage: true`,
le dernier CV conservé pour cette annonce est utilisé, en privilégiant la langue choisie.
Les retouches LaTeX manuelles ne sont pas réinterprétées. Aucun document personnel n'est
stocké en base ; la conservation optionnelle se fait dans `data/application-documents/`.
Voir [Documents de candidature](documents-candidature.md).

## Instructions complémentaires

La fenêtre de choix propose des instructions facultatives distinctes pour la lettre et le message
(4 000 caractères maximum). Elles complètent le profil et l'analyse de l'annonce pour cette
génération uniquement. Les instructions du CV ouvert sont reprises par défaut depuis son aperçu.
Depuis l'annonce, les dernières instructions du format concerné sont prioritaires, sinon celles
du CV de la page ou du CV conservé (langue préférée en priorité). Le champ reste modifiable :
le vider signifie ne transmettre aucune instruction. Les instructions ne remplacent pas le profil,
les contraintes de langue, de format, de véracité et de confidentialité. Ne pas saisir de coordonnées
ni de liens ; le serveur refuse ces données. Avec le stockage activé, les instructions des documents
conformes sont conservées par annonce, type et langue ; sinon elles restent en mémoire de la page.

## Lettre de motivation PDF

La lettre suit quatre à cinq paragraphes, selon la progression Vous – Moi – Nous – Conclusion
(sans titres). Le schéma distingue l’entreprise, l’adéquation du candidat (un ou deux
paragraphes), la contribution future et une conclusion séparée pour les informations pratiques
(disponibilité et mobilité si pertinentes) et la proposition d’entretien.
Elle vise environ 300 à 380 mots, sans longueur fixe : accroche spécifique, preuves concrètes,
complémentarité avec le CV, contribution envisagée et proposition d'entretien. Le prompt exploite
les faits disponibles sur le poste et l'entreprise, sans inventer d'actualité ni effectuer de recherche
Internet. Le présent et le futur sont privilégiés ; les formulations génériques et le conditionnel
de souhait sont évités. La disponibilité n'est précisée que si elle est connue et pertinente.
Les templates A4 de référence utilisent TeX Gyre Heros, comme le CV, et des marges de 25 mm.
Le LLM produit uniquement le corps structuré. Le rendu local ajoute l'objet, le destinataire
par défaut, les coordonnées et la signature à partir de la configuration personnelle du CV.
Le compilateur existant vérifie la conformité A4 sur une page, essaie une version compacte
puis, si nécessaire, une condensation rédactionnelle. En cas d'échec, le LaTeX reste éditable.
L'export PDF exige une compilation conforme. L’éditeur LaTeX, le bouton Recompiler et les exports PDF/TeX permettent de relire et corriger le document.

## Message au recruteur

Un message court ne nécessite pas LaTeX et peut
être copié ou exporté en TXT. Dans la fenêtre de choix, une limite facultative de caractères
peut être saisie avant de sélectionner un message FR ou EN. Elle concerne le texte final,
espaces, sauts de ligne, salutations, signature et mobilité compris. Sans limite, aucune cible
fixe de mots n'est imposée. Le budget de sortie LLM reste indépendant de cette limite.
Un dépassement entraîne une tentative de reformulation, sans troncature ; si elle échoue,
une erreur explicite est renvoyée. Le compteur signale les dépassements après édition manuelle.
Les exemples privés ne sont pas inclus dans le dépôt.

## Aperçu et exports

Lorsque `llm_metadata` est activé, la fenêtre de résultat affiche les tokens d’entrée,
de sortie et de raisonnement disponibles, ainsi que le coût estimé de la lettre ou du
message (réparations et condensation comprises). Le total estimé de candidature correspond
à l’analyse disponible, au CV utilisé s’il y en a un et au document courant, et non à
l’historique de toutes les générations. Un coût manquant donne un total partiel ; aucune
valeur inconnue n’est remplacée par zéro. Ces statistiques restent associées aux documents
conservés, et une recompilation LaTeX ne déclenche aucun nouvel appel LLM.

Le téléchargement intégré au visionneur PDF utilise le même nom que l'export de l'application, de la forme `Lettre_motivation_Prenom_Nom_Entreprise_ja.pdf`. Le fragment `#page=1&view=FitH` demande une ouverture en haut de page, selon le support du navigateur. Les messages sont exportés en TXT ou copiés dans le presse-papiers.
Le PDF est disponible via une URL locale à jeton aléatoire pendant une heure au maximum
(16 aperçus maximum en mémoire, pour le mécanisme d’aperçu lui-même, sans écriture sur disque ni en base, cache HTTP désactivé).
Ces URL ne sont pas journalisées par le serveur web fourni. Après expiration ou redémarrage,
rouvrir le document conservé si disponible, sinon recompiler pour actualiser l'aperçu ; le bouton Enregistrer le PDF reste utilisable tant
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

## Prérequis et dépannage

Le profil et `personal.yaml` doivent être renseignés et le modèle de la tâche lettres/messages disponible. Une analyse réussie et un CV ne sont pas obligatoires. Pour une lettre PDF, démarrer `docker compose --profile cv up -d latex-compiler` ; le message court n’en a pas besoin. Si la sortie est invalide, vérifier le modèle, le budget de sortie et le délai. Si le PDF n’est pas conforme, éditer puis recompiler le LaTeX. Voir [Installation](installation.md) et [Génération du CV](generation-cv.md#service-de-compilation-docker) pour le service partagé.

Si le message a été modifié manuellement, utiliser **Conserver les modifications** lorsque le stockage est actif et que le texte respecte la limite. Sans cette action, télécharger ou copier le texte ne suffit pas à mettre à jour le message conservé.
