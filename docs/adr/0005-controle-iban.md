# ADR 0005 : comparer l'IBAN au document

## Contexte
La première évaluation d'un modèle local ne montrait aucune fausse approbation. Pourtant, trois factures étaient approuvées avec un IBAN faux ou oublié. L'IBAN étant facultatif, aucun contrôle ne le regardait, et l'indicateur ne le comptait pas. L'extracteur à règles masquait ce trou : il ne se trompe jamais d'IBAN.

## Options
- **Rendre l'IBAN obligatoire** : une facture payée par chèque partirait toujours en validation, et un IBAN faux passerait encore.
- **Vérifier sa clé de contrôle** : utile, mais un IBAN oublié ou recopié d'une autre facture passerait. Les IBAN fictifs du jeu de test n'ont pas de clé valide.
- **Le comparer au texte de la facture.**

## Décision
La troisième option. L'IBAN extrait doit figurer dans le texte. S'il n'y en a pas, le texte ne doit pas en montrer un. L'évaluation compte désormais les factures approuvées avec un mauvais IBAN, et la CI échoue s'il y en a une avec les règles.

## Conséquences
- Un modèle ne peut plus inventer ni oublier un IBAN sans qu'un humain soit prévenu.
- Un scan mal lu donne un IBAN faux dans le texte lui-même : ce contrôle ne le voit pas.
- La clé de contrôle resterait à ajouter avec de vraies factures.
