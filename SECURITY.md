# Security policy / Politique de sécurité

## Supported versions / Versions maintenues

The current V3 release line is maintained on a best-effort basis. Historical V1/V2 releases and the demo branch are retained for reference and do not receive security fixes.

La V3 est maintenue dans la mesure des moyens du projet. Les versions historiques V1/V2 et la branche de démonstration ne reçoivent pas de correctifs de sécurité.

## Reporting a vulnerability / Signalement

Please use [GitHub private vulnerability reporting](https://github.com/edoduc/job-assistant/security/advisories/new) if enabled. If unavailable, contact the maintainer privately through their GitHub profile. Do not disclose exploitable details, credentials or personal data in a public issue. Include the affected version, a minimal reproduction with dummy data and the observed impact. There is no guaranteed response time.

Utiliser le signalement privé GitHub ci-dessus lorsqu'il est activé. À défaut, contacter le mainteneur par un canal privé. Ne jamais joindre de données personnelles, secrets, dumps ou CV réels à un ticket public. Indiquer la version, une reproduction minimale avec des données d'exemple et l'impact constaté. Aucun délai de réponse n'est garanti.

## Deployment boundary / Périmètre d'utilisation

Local, single-user application with no login and no multi-user isolation. Keep the web port bound to localhost. Do not deploy it publicly or behind a shared reverse proxy as-is. See [confidentialité et sécurité](docs/securite-confidentialite.md) for deployment assumptions, data flows and limitations.
