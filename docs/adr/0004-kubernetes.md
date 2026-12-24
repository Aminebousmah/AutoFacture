# ADR 0004 : Kubernetes, vérifié à chaque modification

## Contexte
`docker compose` suffit à une démonstration, pas à montrer comment la chaîne survivrait à une panne ou à une mise à jour.

## Options
- **Rester sur compose** : simple, mais une seule machine et aucune reprise.
- **Décrire un cloud précis** : jamais testé sans compte.
- **Des manifestes Kubernetes**, testables sur un cluster jetable.

## Décision
Kubernetes avec Kustomize. La CI crée un vrai cluster avec kind, y déploie l'API en deux exemplaires et PostgreSQL, puis envoie les 40 factures et vérifie où chacune arrive.

Les conteneurs tournent sans droits root, avec un système de fichiers en lecture seule pour l'API. Seule l'API peut joindre la base.

Le secret et les migrations SQL sont créés à part :

```bash
kubectl apply -f k8s/namespace.yaml
kubectl -n autofacture create secret generic autofacture --from-literal=postgres-password=... --from-literal=api-token=...
kubectl -n autofacture create configmap migrations --from-file=db/migrations
kubectl apply -k k8s
```

## Conséquences
- Ce déploiement est réellement exécuté, pas seulement validé.
- PostgreSQL reste en un seul exemplaire, sans sauvegarde : une base gérée serait préférable en production.
- n8n n'est pas inclus.
