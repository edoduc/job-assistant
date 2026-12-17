# Conservation locale des documents de candidature

[Documentation](README.md) · [Guide utilisateur](guide-utilisateur.md)

## Activation

Ajouter ces clés au fichier local `config/web_features.yaml`, en conservant les autres réglages :

```yaml
document_storage: true
llm_metadata: true
```

La conservation est désactivée par défaut. Mettre `llm_metadata: false` pour masquer les
informations techniques LLM (hors page Paramètres). Ce réglage est indépendant de
`prompt_editor` et `token_counter`. Redémarrer le service web après un changement de configuration.

## Utilisation

Sur chaque fiche d'annonce, la section **Documents de candidature** affiche les dernières
versions conservées : CV, lettre et message, séparément en français et anglais. Le stylo ouvre
le document dans sa fenêtre existante, la flèche télécharge le PDF ou le TXT, et la corbeille
supprime la version locale après confirmation. La réouverture ne déclenche ni appel LLM ni
compilation. Une recompilation conforme remplace automatiquement le PDF et son LaTeX ; une
compilation échouée ne remplace pas la version précédente. Pour modifier un message conservé,
utiliser **Conserver les modifications** dans sa fenêtre (la limite de caractères reste appliquée).

Le contenu structuré du CV est également conservé pour la génération d'une lettre ou d'un
message ultérieur. Un CV actif dans la page a priorité ; sinon le stockage privilégie le CV de
même langue, puis le dernier CV disponible. Les retouches manuelles du LaTeX ne sont pas
réinterprétées par le modèle. La recompilation et l'export ZIP du CV utilisent la photo de la
configuration personnelle actuelle. Le PDF conservé est, lui, exactement celui produit par
la compilation réussie.

Les aperçus demandent au visionneur natif la première page et un ajustement horizontal ;
certaines versions de navigateur peuvent ignorer cette indication.

## Données et confidentialité

- Emplacement : `data/application-documents/` (dans Docker `/data/application-documents/`).
  La variable `APPLICATION_DOCUMENTS_DIR` permet de choisir un autre répertoire privé.
- Un fichier JSON par identité d'annonce, type et langue, au maximum six versions par annonce.
  Le fichier contient le PDF encodé en base64 et le LaTeX, ou le texte du message, ainsi que la date et les métadonnées de génération utiles. Le CV contient aussi son contenu structuré filtré.
- Les écritures sont atomiques. En cas d'échec de conservation, l'export du résultat reste
  disponible et un avertissement est affiché.
- Les instructions complémentaires explicites sont conservées avec chaque document conforme,
  séparément par type et langue. Une nouvelle génération sans instruction remplace le commentaire
  précédent par une chaîne vide ; une recompilation le conserve. Les anciens fichiers sans ce champ
  restent compatibles. Les diagnostics détaillés, prompts bruts et jetons d'aperçu ne sont pas conservés.
  Les fichiers contiennent des données personnelles et ne sont pas chiffrés ; protéger le
  répertoire et ses sauvegardes. `data/` est déjà exclu de Git et du contexte Docker.
- Les actions sur les documents sont protégées par le jeton CSRF existant et les réponses ne sont pas mises en cache. L’application reste mono-utilisateur, sans authentification.
  La suppression définitive depuis la fiche web supprime ses documents locaux ; le rejet les conserve. Une erreur de nettoyage des fichiers après suppression SQL est signalée ; elle peut laisser des fichiers orphelins. Les suppressions SQL externes et certaines commandes CLI ne passent pas par cette route web.
  Les aperçus temporaires déjà délivrés restent soumis à leur expiration habituelle.
- Désactiver la conservation masque la bibliothèque et arrête les nouvelles écritures ;
  cela n'efface pas les fichiers précédemment conservés. Réactiver la fonctionnalité pour les
  consulter ou les supprimer depuis la fiche.
- Sauvegarder la base et ce répertoire ensemble pour préserver l'association aux annonces.
  Aucun schéma PostgreSQL ni aucune migration n'est nécessaire.

`llm_metadata` masque visuellement les informations techniques. Ce n'est pas un contrôle
d'accès aux réponses HTTP ni aux données locales ; les paramètres restent consultables.

## En cas de problème

Si la bibliothèque est absente, vérifier `document_storage` puis redémarrer `web`. Si le stockage échoue, exporter le document avant de fermer la fenêtre et contrôler les droits du montage `data/` et l’espace disponible. Restaurer les fichiers avec la base correspondante ; l’identité de l’annonce inclut son identifiant et sa date de première observation. Ne pas modifier les JSON à la main. Le stockage n’est ni un historique de versions ni un service de synchronisation.
