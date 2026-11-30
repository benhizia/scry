# Consignes pour Claude Code

- État du projet et travail restant : `docs/PASSATION.md`. À lire en premier.
- **Scry** (`src/scry`, Python) : outil de build qui lit les headers C++
  (castxml + pygccxml) et génère du code (Jinja), dont la glue et les
  `.rvndesc` de RAVEN (`scry raven`).
- **RAVEN n'est plus ici** : il vit dans le dépôt Vigie (`apps/raven`,
  `libs/flow`), qui lit ce dépôt pour `scry raven` et lance
  `tests/test_raven_e2e.py` contre ses propres binaires. Les headers qui
  servent de corpus aux tests du générateur sont dans `tests/fixtures/raven`.
- Langue : français partout (doc, commentaires, messages de commit, messages
  à l'utilisateur). Les commentaires du code C++ et Python sont sans accents,
  comme le code existant.
- Tests :
  - Scry : `pytest` (certains tests ont besoin de castxml et d'un compilateur,
    et sont sautés sinon) ;
  - chaîne RAVEN de bout en bout : `tests/test_raven_e2e.py`, sauté sans
    binaires RAVEN ; c'est le build de Vigie qui le lance (`RAVEN_BUILD_DIR`).
- Pas de `pkill -f` avec un motif qui apparaît dans la commande elle-même :
  il tue le shell qui l'exécute.
- `scry raven --type` est pris par le filtrage des types : pour une struct
  comme canal, c'est `--struct`.
- Travailler sur une branche, puis PR vers `main`. **Partir de `main`** : c'est
  la seule branche du dépôt, tout y est fusionné. La branche `raven`, qui
  servait d'atelier long, a été supprimée le 1er octobre 2026 — son contenu est
  dans `main` (PR 5 à 8).
