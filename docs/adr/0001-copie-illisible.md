# ADR 0001 : reconnaître la copie d'une facture illisible

## Contexte
Le contrôle de doublon compare des numéros de facture. Un scan dont l'extraction a échoué n'en a pas. Sa copie, elle bien lisible, passait donc tous les contrôles. L'évaluation le montrait : `facture_040`, copie de `facture_021`, était approuvée à tort.

## Options
- **Bloquer toutes les factures** tant qu'un document illisible attend : sûr, mais un seul scan arrêterait toute la chaîne.
- **Comparer la ressemblance des textes** et bloquer au-dessus d'un seuil : les factures mensuelles d'un même fournisseur se ressemblent toutes, donc beaucoup de fausses alertes.
- **Chercher des preuves** dans le texte du document illisible : numéro, total et date.

## Décision
La troisième option. Le texte lu est conservé même quand l'extraction échoue, IBAN masqué. Une recherche vectorielle pgvector propose les 20 documents en attente les plus proches, puis le code cherche les trois preuves dans leur texte. Deux sur trois suffisent à bloquer.

La recherche propose, elle ne décide jamais. Elle compare tous les documents en attente, sans index approché, pour n'en manquer aucun. Les vecteurs sont des trigrammes de caractères hachés : aucun modèle à charger, et une erreur d'OCR n'en change que quelques-uns.

## Révision
La règle ne visait d'abord que les extractions en échec. La deuxième évaluation du modèle local a montré que c'était trop étroit : il avait lu `facture_021`, mais sans son SIRET, et la copie repassait. Sont maintenant comparés tous les documents que personne n'a validés, en échec ou en attente de validation.

## Conséquences
- Un original approuvé avec un numéro mal lu échappe encore à ce contrôle.
- Un abonnement mensuel au même montant n'est pas bloqué : seul le total concorde.
- Les confusions fréquentes de l'OCR, comme O et 0 ou l et 1, sont neutralisées pour le numéro.
- Un scan trop abîmé pour livrer deux preuves laisse encore passer sa copie.
