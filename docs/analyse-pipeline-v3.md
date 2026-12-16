# Analyse d'offres — pipeline LLM

[Documentation](README.md) · [Architecture](architecture.md)

Ce fichier décrit le pipeline courant malgré son nom historique. Les versions effectives sont définies dans [`semantic/versions.py`](../src/job_assistant/semantic/versions.py) : `v10-canonical-offer-fields` pour le prompt et `analysis-v5-interim` pour le schéma de référence. Les anciens résultats restent affichables.

## Déclenchement et traitement

L'import volontaire et la première ouverture d'une annonce sans analyse demandent une tâche persistante. Le worker charge le profil, l'offre et les réglages `analysis` du fichier LLM. La réanalyse individuelle reste possible ; le dernier résultat réussi est conservé pendant la tentative et en cas d'échec. Le traitement ne marque pas l'offre comme postulée.

```mermaid
flowchart LR
    A[Profil et offre] --> B[Prompt et filtrage]
    B --> C[Client LLM]
    C --> D[Validation JSON]
    D --> E[Contrôle des métadonnées]
    E --> F[Résultat et traçabilité en base]
    D -->|Échec récupérable| G[Relance courte]
    G --> C
```

L'approche nominale repose sur un appel de conseiller, au lieu de trois étapes séparées. Une tentative de récupération peut être effectuée si la sortie est invalide ; le client fournisseur peut également retenter une requête selon l'erreur. Il ne faut donc pas interpréter « un appel » comme une garantie de coût ou de nombre de requêtes réseau.

## Prompts et fournisseurs

`semantic/prompts.py` contient le rôle système et le gabarit utilisateur. Le profil inclut les expériences, formations, projets, compétences, langues, qualités et aspirations. Les durées d'expérience calculées sont fournies au modèle. Le texte de l'offre et les données de profil sont des données non fiables ; le prompt demande d'ignorer leurs éventuelles instructions. Le filtrage retire les données privées détectées et la déclaration de mobilité utilisée pour les documents. Le résultat doit être en français.

`semantic/llm_client.py` choisit Ollama, Hugging Face ou OpenAI à partir de l'identifiant du modèle. La fenêtre, la limite de sortie, le délai et, selon le fournisseur, la température ou le raisonnement s'appliquent via la configuration de tâche. Voir [Configuration](configuration.md#modèles-et-réglages-par-tâche).

## Résultat structuré

La sortie concise est validée dans `semantic/ollama.py` (`ConciseAnalysis`, puis résultat compatible avec `Analysis`). Les listes sans information restent vides et les valeurs inconnues peuvent être nulles.

| Clé | Contenu |
| --- | --- |
| `offer_metadata`, `offer_facts` | Propositions structurées et faits d'offre, avec provenance lorsque requise |
| `missions` | Missions principales et technologies citées |
| `technical_fit` | Score, confiance, compétences correspondantes, transférables, manquantes ou à confirmer, exigences bloquantes |
| `career_fit` | Score, confiance, intérêt et réserves au regard des aspirations, apprentissage et perspectives |
| `additional_information` | Informations complémentaires utiles, contraintes, rémunération, langues, questions décisives |
| `conclusion` | Recommandation, confiance, principaux arguments et points de vigilance |

Le prompt demande deux évaluations distinctes, arrondies au multiple de 5, avec possibilité d'abstention si les informations manquent. Il demande de pondérer les compétences, l'expérience et les autres prérequis pour la compatibilité technique ; les missions, l'intérêt, l'apprentissage et la valorisation du parcours pour les aspirations. Les pondérations sont des consignes du prompt, pas une formule déterministe appliquée par le serveur. Les recommandations vont de fortement recommandée à non recommandée. Le code vérifie le contrat de sortie et certaines règles factuelles ; il ne valide pas exhaustivement le jugement du modèle.

## Enrichissement des annonces

Les six champs de référence sont intitulé, entreprise, lieu, expérience, contrat et télétravail. Les propositions doivent satisfaire les validations de provenance, de confiance et d'extraits littéraux ; un conflit non résolu reste ambigu ou inconnu. Les données structurées fiables et les corrections manuelles priment. Les informations inconnues ne deviennent pas des valeurs négatives ; le code ne confond pas l'expérience de l'entreprise avec celle exigée du candidat. Le snapshot brut n'est jamais réécrit par une correction.

## Personnalisation et comptage

Lorsque `prompt_editor` est actif, l'éditeur de la fiche affiche les prompts système et utilisateur, avec aperçu Markdown et édition. L'enregistrement personnalise cette annonce sans modifier le profil ni le gabarit global ; le rétablissement revient aux prompts par défaut. Conserver les balises `<profil_candidat>` et `<offre_emploi>` pour la répartition des tokens. Les prompts d'analyse personnalisés sont persistants en base, contrairement aux gabarits de documents conservés dans la session du navigateur.

Le comptage exact d'entrée utilise le tokenizer Ollama, incluant la structure conversationnelle. Les barres distinguent profil, annonce, instructions et sortie réservée. Si le calcul est indisponible, aucune approximation n'est affichée comme exacte. Le contexte peut être insuffisant : augmenter le contexte si le modèle le permet, réduire la taille des données ou adapter le budget de sortie. Le contrôle n'assure pas que le fournisseur conservera intégralement un prompt trop long.

## Traçabilité et limites

Les résultats gardent modèle, fournisseur, versions de prompt/schéma, empreintes du contexte effectif, durée, usage retourné, nombre de tentatives et estimation de coût lorsqu'elle est calculable. Les clés de cache et d'identité d'analyse tiennent compte du contexte et des versions. Une modification explicite du prompt est prise en compte lors d'une nouvelle analyse. Le mode `LLM_DEBUG=1` ajoute des traces locales sensibles ; ne pas les publier. `llm_metadata: false` ne fait que masquer leur présentation.

L'analyse IA est une aide à la décision. Elle ne remplace ni le classement déterministe ni la vérification humaine de l'offre et des conditions d'embauche. Aucune candidature n'est envoyée automatiquement.
