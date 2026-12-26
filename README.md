# AutoFacture

**De l'email à la décision : chaque facture fournisseur est lue, extraite, contrôlée par du code déterministe, puis rangée ou soumise à une validation en un clic, avec une trace complète de qui a décidé quoi.**

Automatisation n8n + IA pensée pour une PME. Le principe tient en une phrase : **le LLM extrait, il ne décide pas.** Un total faux reste bloqué, même si le modèle se dit certain de l'avoir bien lu.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![n8n](https://img.shields.io/badge/n8n-auto--h%C3%A9berg%C3%A9-EA4B71?logo=n8n&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![Claude API](https://img.shields.io/badge/API%20Claude-extraction-D97757?logo=anthropic&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-mod%C3%A8le%20local-000000?logo=ollama&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)
![dbt](https://img.shields.io/badge/dbt-postgres-FF694B?logo=dbt&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-kind-326CE5?logo=kubernetes&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green)

> **Aucune facture réelle dans ce dépôt.** `samples/` contient 40 factures factices générées par `samples/generate.py`, avec leur vérité terrain. Fournisseurs, SIRET et IBAN sont inventés.

**Sommaire** : [Le flux](#le-flux) · [Les contrôles](#les-contrôles) · [Ce que voit le valideur](#ce-que-voit-le-valideur) · [Évaluation](#évaluation) · [Ce qui entoure la chaîne](#ce-qui-entoure-la-chaîne) · [Démarrage](#démarrage) · [Comment c'est construit](#comment-cest-construit) · [Limites](#limites)

## Le flux

```mermaid
flowchart TD
    A["Email avec PDF"] --> B["n8n<br/>filtre et envoie le fichier"]
    B --> C["API FastAPI<br/>hash SHA-256"]
    C -- "déjà vu" --> Z["Rien de plus : idempotent"]
    C --> D{"Texte natif ?"}
    D -- oui --> E["Extraction<br/>sortie validée par schéma"]
    D -- non --> F["OCR Tesseract"] --> E
    E --> G["Contrôles déterministes<br/>montants, SIRET, doublon, fournisseur, confiance"]
    G -- "tout est conforme" --> H["PostgreSQL + Drive + Google Sheets"]
    G -- "au moins une anomalie" --> I["Telegram<br/>Valider / Rejeter / Corriger"]
    I --> J["Décision tracée avec son auteur"]
```

## Les contrôles

| Contrôle | Règle | En cas d'échec |
|---|---|---|
| **Montants** | HT + TVA = TTC à ±0,01 €, et les lignes de TVA somment au total | Validation humaine |
| **SIRET** | 14 chiffres, clé de Luhn, existence via l'API Recherche d'entreprises, avec cache | Validation humaine |
| **Doublon** | Même fournisseur et même numéro, ou même fichier | Statut `duplicate`, validation humaine |
| **Copie d'un document en attente** | Au moins deux preuves (numéro, total, date) retrouvées dans le texte d'un document mal lu ou pas encore validé | Statut `duplicate`, validation humaine |
| **IBAN** | L'IBAN extrait figure dans le texte de la facture ; s'il manque, le texte n'en contient pas | Validation humaine |
| **Fournisseur** | Présent dans la table `suppliers` | Validation humaine |
| **Confiance** | Chaque champ au-dessus du seuil, réglable | Validation humaine |

Si le registre SIRET ne répond pas, la facture part en validation : le système ne devine jamais.

## Ce que voit le valideur

Sortie réelle de l'API sur un doublon du jeu de test, telle qu'envoyée au message Telegram. L'IBAN y est masqué :

```text
Facture à valider (c305bda5)
Fournisseur : Transports Imaginaires
N° : FA-2025-1002 du 2025-03-11
TTC : 4198.79 EUR
IBAN : FR** **** 5098
À vérifier :
- Doublon : facture FA-2025-1002 déjà enregistrée : 964a8ec8c9c94813aa2037c57dc45115
- Fournisseur : nouveau fournisseur : Transports Imaginaires
```

Boutons : **Valider**, **Rejeter**, **Corriger**. La trace d'audit de cette facture après un rejet :

```text
received → text_read → extracted → checked → duplicate → human_reject (telegram:demo)
```

## Évaluation

Deux extracteurs sont mesurés sur les 40 factures factices, dont 8 scannées passées à l'OCR, dans GitHub Actions :

| Mesure | Règles | Modèle local, qwen2.5:3b |
|---|---:|---:|
| Factures dont l'extraction aboutit | 30 sur 40 | **40 sur 40** |
| Champs exacts sur ces factures | 100 % | 93 % |
| Factures correctement orientées | **30 sur 40** | 25 sur 40 |
| Factures traitées sans intervention | **23 sur 40** | 17 sur 40 |
| **Fausses approbations** | **0** | **0** |
| **Approuvées avec un mauvais IBAN** | **0** | **0** |
| Temps moyen par facture, sans carte graphique | 0,23 s | 43 s |

**Claude n'a pas encore été évalué**, faute de clé API dans mon environnement de développement. Aucun chiffre de précision ni de coût n'est donc publié pour lui. Pour le mesurer :

```bash
uv run python eval/run.py --samples samples/ --extractor llm
```

Comment lire ces chiffres :

- **Le modèle local lit tout, mais pas tout juste.** Fournisseur, numéro, dates, HT et TTC sont exacts sur les 40 factures. Il se trompe de SIRET sur 13 d'entre elles et d'IBAN sur 10. Un chiffre oublié suffit, et les contrôles envoient alors la facture à un humain.
- **Il a servi à trouver deux failles.** La première mesure approuvait trois factures avec un IBAN faux ou oublié ([ADR 0005](docs/adr/0005-controle-iban.md)). La deuxième approuvait une copie dont l'original avait été lu sans SIRET ([ADR 0001](docs/adr/0001-copie-illisible.md)). Les contrôles ont été renforcés après chacune : ces 40 factures ont donc servi à corriger la chaîne, pas seulement à la noter.
- **Ses réponses varient.** Deux mesures avec le même modèle et le même prompt donnent 26 puis 25 factures bien orientées. Lors de la dernière, l'original a été lu avec son SIRET : c'est un test, et non cette mesure, qui prouve la seconde correction.
- **Les 100 % des règles ne prouvent pas leur qualité.** Elles ont été écrites en connaissant les mises en page du générateur. Elles échouent sur les 10 factures à mise en page libre, que le modèle local lit, mais qui finissent toutes en validation humaine.
- **Un échec reste sûr.** Les 10 factures que les règles ne lisent pas partent en validation humaine au lieu d'être approuvées.
- **La fausse approbation a disparu.** `facture_040` copie `facture_021`, un scan que les règles n'ont pas su lire. Elle était approuvée à tort. Elle est maintenant bloquée : son numéro, son total et sa date se retrouvent dans le texte du document illisible ([ADR 0001](docs/adr/0001-copie-illisible.md)). La CI refait cette évaluation à chaque modification et échoue si une facture est approuvée à tort.

## Ce qui entoure la chaîne

- **Modèle local.** `EXTRACTOR=ollama` lit les factures avec un modèle ouvert, sans qu'elles quittent la machine ([ADR 0002](docs/adr/0002-modele-local.md)).
- **pgvector.** Il retrouve les documents en attente proches d'une nouvelle facture, puis le code cherche des preuves dans leur texte ([ADR 0001](docs/adr/0001-copie-illisible.md)).
- **dbt.** Parcours de chaque facture, dépenses par fournisseur et montants inhabituels ([ADR 0003](docs/adr/0003-dbt.md)).
- **Kubernetes.** La CI déploie la chaîne sur un vrai cluster jetable et y envoie les 40 factures ([ADR 0004](docs/adr/0004-kubernetes.md)).

## Démarrage

```bash
cp .env.example .env      # renseigner les secrets
uv sync
uv run python samples/generate.py --out samples --count 40 --seed 42
uv run python eval/run.py --samples samples/
uv run pytest -q && uv run ruff check .
```

Pile complète (n8n, API, PostgreSQL) :

```bash
docker compose up -d --build --wait
docker compose exec -T postgres psql -U autofacture -d autofacture < db/seed_demo.sql
docker compose exec -T n8n n8n import:workflow --input=/workflows/autofacture.json
```

Une base créée avant l'ajout de pgvector garde son volume : y appliquer `db/migrations/002_unread_texts.sql` à la main.

Sans clé API, `EXTRACTOR=rules` fait tourner le flux. Comme les SIRET des exemples n'existent pas, `SIRET_CHECK=format` évite qu'ils soient tous rejetés par le registre public. Ce mode est réservé à la démonstration.

n8n est alors sur `http://localhost:5678`. Le workflow importé demande de connecter vos comptes Gmail, Google Drive, Google Sheets et Telegram, puis de renseigner l'identifiant du classeur.

## Comment c'est construit

- **Montants en `Decimal`.** Ils transitent même en chaîne de caractères depuis le modèle, pour qu'aucun flottant n'intervienne.
- **Prompt versionné.** `prompts/extract_v1.md`. Chaque facture garde la version du prompt et du modèle utilisés.
- **Audit.** La table `invoice_events` trace chaque étape, avec son auteur et sa date.
- **Idempotence.** Un même PDF retraité renvoie la même facture, sans nouvel appel d'extraction ni nouvelle ligne.
- **Données sensibles.** L'IBAN est masqué dans les messages, et un filtre le masque dans tous les logs.
- **Injection de prompt.** Le texte de la facture est traité comme une donnée, et les contrôles restent indépendants de ce que le modèle répond.

```
api/
  main.py          /extract, /validate, /health, /invoices/{id}/events
  pipeline.py      lecture, extraction, contrôles, décision
  extractor.py     LLM et règles
  pdf_text.py      pdfplumber puis OCR
  local_llm.py     extraction par un modèle local, avec Ollama
  checks/          amounts, siret, duplicates, unread, iban, suppliers
  store.py         PostgreSQL ou mémoire
  notify.py        message et boutons Telegram
  masking.py       masquage de l'IBAN
prompts/           prompts versionnés
n8n/workflows/     workflow exporté
db/migrations/     schéma SQL
dbt/               tables d'analyse et leurs tests
k8s/               déploiement Kubernetes
samples/           factures factices et vérité terrain
eval/              évaluation champ par champ
```

Le test d'intégration sur un vrai PostgreSQL se lance avec `TEST_DATABASE_URL=postgresql://... uv run pytest`. Il a révélé trois défauts que les tests en mémoire ne voyaient pas : deux violations de contrainte et une perte de la version du prompt.

## Limites

- **Claude non évalué**, et un seul modèle local mesuré, un petit : un plus grand ferait sans doute mieux, mais plus lentement.
- **Workflow n8n non exécuté avec de vrais comptes.** Il s'importe dans n8n, mais l'email, Drive, Sheets et Telegram n'ont pas été testés de bout en bout, faute de comptes connectés. Il n'y a donc pas encore de capture de la validation dans Telegram.
- **Changement d'IBAN non détecté.** L'IBAN est comparé au document, pas à celui des factures précédentes du même fournisseur. Une fausse facture bien imitée passerait ce contrôle.
- **Bouton Corriger.** Il relance les contrôles, mais la saisie des valeurs passe par `POST /validate`. Il n'y a pas de formulaire dans Telegram.
- **Jeu de test généré.** Peu de variété par rapport à de vraies factures, et une OCR facile sur des scans propres.
- **Cache SIRET en mémoire.** Il repart de zéro à chaque redémarrage.

## Licence

MIT
