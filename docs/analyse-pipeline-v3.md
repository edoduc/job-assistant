# Analyse d'une annonce

Une importation volontaire déclenche une analyse individuelle. Il est également possible de la relancer depuis sa fiche. Les demandes sont stockées dans PostgreSQL ; le worker les exécute indépendamment du navigateur. Les paramètres et entrées sont figés pour la demande. Le dernier résultat réussi reste visible en cas d'échec.

OpenAI reçoit le profil professionnel filtré et le texte de l'offre, avec un schéma JSON. Le résultat couvre les missions, l'adéquation technique, les aspirations, les points de vigilance, les données de l'annonce et la recommandation. Les deux scores sont indépendants (0–100), arrondis par pas de cinq, et restent absents si le modèle ne peut les établir. Aucun classement ou score par règles ne complète le jugement.

Les propositions de faits doivent être justifiées par le texte ; les corrections manuelles sont prioritaires. La réponse est validée avant stockage et une réparation bornée est possible. L'utilisateur garde le dernier mot.

L'éditeur de prompts facultatif permet de consulter ou d'adapter la requête. Les statistiques d'usage et le coût estimatif réellement retournés par l'API peuvent être masqués avec `llm_metadata: false`. Aucun comptage préalable n'est exécuté.
