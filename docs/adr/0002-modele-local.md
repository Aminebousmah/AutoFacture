# ADR 0002 : un modèle ouvert, exécuté sur place

## Contexte
L'extraction par l'API Claude demande une clé, et les factures sortent de l'entreprise. Faute de clé, aucune extraction par LLM n'avait été mesurée.

## Options
- **Attendre une clé** : rien n'est mesuré.
- **Un modèle ouvert derrière une API tierce** : les factures sortent quand même.
- **Un modèle ouvert exécuté sur place**, avec Ollama.

## Décision
Ollama, avec le même prompt et le même schéma que Claude. Le serveur ne choisit que des mots qui respectent le schéma. Une réponse invalide part en validation humaine.

La CI peut lancer l'évaluation complète sur les 40 factures, sans clé ni carte graphique.

## Conséquences
- Une PME peut garder ses factures chez elle.
- Un petit modèle se trompe davantage. Les contrôles déterministes restent la seule autorité.
- La mesure porte sur ce modèle précis. Elle ne dit rien de la précision de Claude.
