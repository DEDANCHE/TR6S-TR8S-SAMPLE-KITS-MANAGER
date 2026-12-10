# Feuille de route — Roland TR-6S & TR-8S Sample & Kits Manager

État de référence : **version 0.1.0**.

> **Livré** : disponible dans le code. **Partiel** : les fonctions de base existent, mais restent limitées ou demandent des essais matériels. **Prévu** : pas encore implémenté.

## Fonctions livrées

- Interface Qt de gestion des kits TR-8S (11 pads) et TR-6S (6 pads), avec valeurs de pad, couleurs et gestion du nom du kit.
- Bibliothèque locale : recherche, filtres, scan de dossiers, pré-écoute et chargement des échantillons.
- Affichage de forme d'onde avec sélection de trim; les commandes DSP et curseurs sont regroupés sous la forme d'onde.
- Édition de kits `.t8k`/`.t6k`, conversion entre machines, export SD/ZIP et sauvegarde/restauration de carte SD via le CLI.
- Fichiers pattern `.t8p`/`.t6p` : création, ouverture, sauvegarde, conversion et export SD/ZIP. L'éditeur graphique présente 16 pas et les variations A–H.
- Transfert USB MIDI de kits : détection des ports, préflight, envoi vers un slot et annulation.
- Outils CLI pour construire des kits, extraire les échantillons intégrés, générer des kits depuis une bibliothèque et inspecter les fichiers.

## Partiel — à valider et compléter

- **Transfert USB matériel** : le transport et le préflight sont implémentés; les essais sur TR-8S et TR-6S réels, sur les différents systèmes, restent nécessaires.
- **Édition des patterns** : l'interface actuelle permet d'activer les pas et de régler le nom, le BPM, la variation et la longueur (jusqu'à 16 pas dans l'interface). Le format conserve jusqu'à 32 pas et les données de motion, mais ces paramètres avancés ne sont pas éditables dans l'interface.

## Prévu

1. Ajouter des contrôles d'édition pattern pour accent, flam, sub-step, probabilité et motion.
2. Étendre l'interface pattern à 32 pas et clarifier les limites de conversion entre machines.
3. Valider les transferts et les opérations de mémoire sur du matériel réel avant de documenter des capacités USB supplémentaires.
4. Évaluer une lecture de pattern et une synchronisation MIDI Clock; ces fonctions ne sont pas actuellement proposées par l'interface.

Les paquets se construisent avec les scripts locaux `build_windows.bat`, `build_macos.sh` et `build_linux.sh`. Ce dépôt ne contient actuellement pas de workflows GitHub Actions.
