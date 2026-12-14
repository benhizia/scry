# Scry : pistes d'amélioration

Brainstorm structuré sur ce qui rendrait Scry plus fiable, plus utile au
quotidien sur un système observé, et plus simple à adopter. Chaque piste est
rattachée à un problème observé ou mesuré, et chiffrée en valeur, effort et
risque. Le document remplace la liste de la section 9 du README, devenue en
partie obsolète (diff d'ABI, démo live et tests du modèle sont faits).

Les efforts sont des estimations, en jours de travail pour quelqu'un qui
connaît le code : **S** ≤ 2 j, **M** 3 à 5 j, **L** 1 à 3 semaines.

---

## 1. Résumé

Scry fait aujourd'hui ce qu'il promet, sous Linux comme sous Windows : modèle
fidèle au compilateur, vérification d'ABI, lecture live, Python embarqué sans
copie, 361 tests. Trois faiblesses dominent :

1. **Rien n'est validé automatiquement sur la vraie cible.** MSVC et le
   visualiseur DirectX ont depuis été rejoués à la main, sous `cl` et sous
   Visual Studio, Scry comme RAVEN (voir A2) ; mais il n'y a toujours **aucune
   CI**, donc rien qui empêche cette validation de se périmer au prochain
   commit.
2. **Le Python embarqué savait seulement lire et écrire des données.** Les
   fonctions du header (B1) et les vues sur `std::vector` (B2) sont faites et
   fusionnées : un script pilote désormais, au lieu de reposer des variables.
   Le **rechargement à chaud** (B3) est fait lui aussi : un scénario corrigé
   rejoue dans la seconde, sans relancer le système observé. Cet axe est clos pour
   l'essentiel ; ne restent que des raffinements (B4, B7 à B9).
3. **L'outil passe mal à l'échelle d'un vrai header tiers.** Le filtrage des
   types est fait (C1, fusionné) ; restent un parsing à froid lent (9,3 s
   mesurées sur un header qui tire la STL) et un code généré monolithique.

**Les cinq pistes à lancer en premier** (détail dans les fiches) :

| # | Piste | Pourquoi maintenant | Effort |
|---|---|---|---|
| A1 | CI GitHub Actions Linux + Windows/MSVC | valide enfin la cible réelle à chaque push | M |
| B1 | Fonctions du header exposées en Python | passer de « lire/écrire » à « piloter » | M | **fait** |
| B2 | `std::vector`, `std::string` et pointeurs+taille en vues Python | les interfaces réelles en sont pleines | M | **fait** |
| C1 | Filtrage des types (IHM, CLI, config) | conditionne l'usage sur un vrai header | S | **fait** |
| B3 | Rechargement à chaud des scripts embarqués | cycle de mise au point en secondes, sans relancer le système observé | S | **fait** |

---

## 2. État des lieux

### Ce qui marche, et comment on le sait

| Domaine | Preuve |
|---|---|
| Modèle et parsing | corpus de 17 headers passé par castxml et g++, avec et sans membres non publics |
| Garantie d'ABI | `static_assert` compilés par g++ ; `-D_GLIBCXX_DEBUG` détecté comme divergence |
| C++ généré | compilé en `-Wall -Wextra -Werror`, exécuté en headless contre Dear ImGui |
| Mémoire partagée | 300 lectures sous écriture continue, 0 copie déchirée (Python/Linux, et C++ nativement sous Windows) |
| Python embarqué | hôte C++ + module généré, octets relus aux offsets du modèle ; démo CMake |
| Cible Windows | suite Scry complète sous `cl` ; RAVEN construit et exécuté sous MSVC 19.44, trois suites CTest et 8 tests Python, sans un avertissement en `/W4` |
| Performance Python | 60 ns (élément numpy) à 420 ns (écriture globale), ~4 µs par cycle type |

### Ce qui manque ou coince

| Constat | Mesure ou source |
|---|---|
| Aucune CI | pas de dossier `.github/` : la validation Windows est manuelle, donc périssable |
| Réseau éprouvé en boucle locale seulement | désormais l'affaire de Vigie (RAVEN y a déménagé) : relais multicast avec interface et TTL réglables, testé sous Windows et Linux ; une carte physique reste à éprouver |
| ~~Parsing lent à froid~~ | cache actif par défaut (E1) : 1,24 s à froid, 0,07 s avec cache sous Windows (cl) |
| Compilation des bindings lente | ~20 s pour un module pybind11 sur un seul header |
| ~~STL ignorée par les bindings~~ | `std::vector` et les paires pointeur + compteur sont exposés (B2) ; `std::map` non |
| ~~Aucune fonction exposée~~ | fonctions libres et méthodes publiques non virtuelles exposées (B1) ; les virtuelles non, faute de classe relais |
| ~~Code mort~~ | `SharedMemorySource` retiré (F1, 6 déc. 2026) : `runtime/shm.py` le remplace |
| ~~Lint résiduel~~ | `ruff check .` propre sur `src/`, `tests/` et `autotest/` (F1) |
| Gros modules | `parsing/introspect.py` 1114 lignes, `codegen/pybind.py` 1384 lignes : B1 et B2 les ont encore alourdis |

---

## 3. Méthode de priorisation

- **Valeur** (1 à 5) : ce que la piste débloque pour l'usage visé, un
  système observé C++ dont on lit, vérifie et pilote les interfaces.
- **Effort** : S, M, L (voir plus haut).
- **Risque** : ce qui peut faire échouer ou coûter plus que prévu.
- **Priorité** : P1 à lancer maintenant, P2 ensuite, P3 opportuniste.

---

## 4. Vue d'ensemble

| ID | Piste | Axe | Valeur | Effort | Priorité |
|---|---|---|---|---|---|
| A1 | CI Linux + Windows/MSVC | Fiabilité | 5 | M | P1, fait |
| A2 | Rejouer `scry verify` et la démo sous MSVC réel | Fiabilité | 5 | S | P1, fait |
| A3 | Test d'ordre des champs de bits compilé et exécuté | Fiabilité | 3 | S | P2, fait |
| A4 | Détection des conteneurs STL illisibles à distance | Fiabilité | 3 | S | P2 |
| A5 | Offset des bases virtuelles sur l'objet complet | Fiabilité | 2 | M | P3 |
| B1 | Fonctions du header exposées en Python | Python embarqué | 5 | M | P1, fait |
| B2 | Vues Python sur `std::vector`, `std::string`, pointeur + taille | Python embarqué | 5 | M | P1, fait |
| B3 | Rechargement à chaud des scripts | Python embarqué | 4 | S | P1, fait |
| B4 | Vue numpy structurée d'une struct entière | Python embarqué | 4 | M | P2 |
| B5 | Budget de temps par tick et profilage | Python embarqué | 4 | S | P2, fait |
| B6 | Mode lecture seule et liste blanche d'écriture | Python embarqué | 3 | S | P2, fait |
| B7 | Enregistrement et rejeu d'un vol | Python embarqué | 4 | L | P2 |
| B8 | Métadonnées des commentaires : unités, bornes | Python embarqué | 4 | M | P2 |
| B9 | Autotest : couverture des interfaces et fuzzing borné | Python embarqué | 3 | M | P3 |
| C1 | Filtrage des types | Observation | 5 | S | P1, fait |
| C2 | Édition des valeurs dans les IHM | Observation | 4 | S | P2 |
| C3 | Courbes live (ImPlot) | Observation | 4 | M | P2 |
| C4 | Points de surveillance : alerte sur condition | Observation | 3 | S | P2 |
| C5 | Transport réseau (UDP) en plus de la mémoire partagée | Observation | 3 | M | P3 |
| C6 | Conseiller de layout : padding récupérable | Observation | 2 | S | P3 |
| D1 | Instanciations de templates déclarées dans la config | Modèle | 4 | S | P2 |
| D2 | Cibles 32 bits et big-endian | Modèle | 2 | M | P3, en partie (`.rvndesc`) |
| D3 | Diff d'ABI : renommages et déplacements | Modèle | 2 | S | P3 |
| D4 | Schéma JSON versionné du modèle | Modèle | 2 | S | P3 |
| D5 | Glue pour RAVEN : tables de canaux et d'adresses | Modèle | 4 | M | P2, fait autrement (`scry raven`) |
| E1 | Cache de parsing par défaut, mesuré et documenté | Adoption | 4 | S | P1, fait |
| E2 | Bindings découpés en plusieurs unités de compilation | Adoption | 3 | M | P2 |
| E3 | Paquet installable : wheel, castxml en dépendance | Adoption | 3 | S | P2 |
| E4 | Intégration CMake de première classe | Adoption | 4 | M | P2 |
| F1 | Nettoyage : code mort, lint, README | Dette | 2 | S | P1, fait |
| F2 | Découpage de `introspect.py` et `pybind.py` | Dette | 2 | M | P3 |

---

## 5. Fiches détaillées

### Axe A : fiabilité et validation sur la vraie cible

#### A1. CI GitHub Actions Linux + Windows/MSVC · P1 · M · **fait**

**Fait** (6 déc. 2026) : `.github/workflows/ci.yml`. À chaque PR et sur `main` :
`ruff check .`, puis `pytest` complet sous `ubuntu-latest` (g++) et
`windows-latest` (cl), avec le vrai castxml (PyPI), Dear ImGui cloné au tag
testé et les extras `ui`. 357 tests passent des deux côtés ; seuls sautent les
5 tests de bout en bout de RAVEN, qui se testent dans Vigie. Le premier passage
a trouvé trois défauts, corrigés : le rechargement à chaud rejouait l'ancien
code quand deux enregistrements tombaient dans la même seconde avec la même
taille (`.pyc`) ; `scry verify` n'isolait pas le message des `cl` récents
(« static assertion failed ») ; deux tests supposaient MSVC sous Linux.
Pas encore : la démo `autotest/run_demo` et `scry viewer` en CI.

**Problème.** Le chemin Windows fonctionne sous `cl.exe`, mais seulement
parce que quelqu'un l'a lancé à la main (A2). Aucune régression n'est détectée
automatiquement : la prochaine divergence MSVC passera inaperçue jusqu'à ce que
quelqu'un repense à rejouer la suite. C'est ce qui rend cette piste plus
urgente depuis, et non moins.

**Proposition.** Deux jobs :
- `ubuntu-latest` : `pip install -e ".[dev]" castxml pybind11 numpy`, `ruff`,
  `pytest` complet (corpus, headless ImGui, Python embarqué), démo
  `autotest/run_demo.sh` ;
- `windows-latest` : MSVC, `scry check`, `scry verify` sur le corpus,
  compilation du visualiseur natif, `autotest\run_demo.bat`.

**Esquisse.** `.github/workflows/ci.yml` ; cacher `third_party/imgui` et le
cache pygccxml. Les tests qui sautent sans toolchain (`test_corpus.py`,
`test_pybind_embed.py`) tournent alors pour de vrai.

**Risque.** Le runner Windows manque de castxml : `pip install castxml` le
fournit. Temps de CI : ~5 min Linux, ~10 min Windows, acceptable.

**Réussite.** Un badge vert sur `main`, et une PR qui casse l'ABI échoue.

#### A2. Rejouer `scry verify` et la démo sous MSVC réel · P1 · S · **fait**

**Problème.** Deux points restaient non vérifiés : `offsetof` sur membres
hérités avec `cl` (repli prévu : `[codegen] abi_inherited = false`), et la démo
`run_demo.bat` depuis le passage au module généré.

**Proposition.** Session manuelle sur le poste Windows, puis intégrer les cas
dans A1. Corriger ce qui casse.

**Fait.** En deux temps. D'abord la chaîne d'outils de test elle-même, rendue
indépendante du compilateur (`tests/toolchain.py`), ce qui a fait tomber les
tests d'intégration sautés : la suite passe entière sous `cl`. Cela a révélé un
vrai défaut, `apply_vcvars` empilant l'environnement à chaque appel jusqu'à ce
qu'aucun sous-processus ne démarre. Ensuite RAVEN, construit et **exécuté** sous
MSVC 19.44 : trois suites CTest, 8 tests Python, aucun avertissement en `/W4`,
visualiseur DirectX compris. Détail et commandes dans
[PASSATION.md](PASSATION.md) § 1.3.

**Ce qui reste.** La validation est manuelle, donc périssable : c'est A1 qui la
rendra durable. Et tout s'est joué en boucle locale, sur une seule machine.

#### A3. Test d'ordre des champs de bits · P2 · S · **fait**

**Fait** (6 déc. 2026) : `tests/test_ordre_bits.py`. Un programme compilé donne à chaque
champ de bits d'un header d'essai une valeur connue (voisins à 0, puis à 1), vide les
octets, et deux décodages doivent la retrouver : celui de Scry en Python, et celui des
lignes `bits` du `.rvndesc`, fait comme Vigie. Le header couvre une unité de 32 bits avec un
champ signé, des types mélangés (MSVC ouvre une unité à chaque changement de type, GCC non),
une unité de 64 bits, des bits après un membre ordinaire, et une struct `#pragma pack(1)`.
Il tourne sous cl en local et sous g++ en CI.

Résultat : le `.rvndesc` était juste partout ; le décodage Python avait deux défauts,
corrigés : il n'étendait pas le signe (`-10` sur 5 bits lu `22`), et il lisait la taille
entière du type à partir de l'octet du premier bit, donc débordait de la struct pour le
dernier champ (`None`).

**Problème.** Le décodage suit les offsets de castxml, mais l'ordre
d'allocation des bits n'est pas normalisé : jamais confronté au compilateur.

**Proposition.** Générer un petit programme qui écrit chaque champ de bits
d'une instance, en vide les octets, et comparer au décodage Python
(`runtime/memory.decode`). Même principe que `tests/cpp/pybind_host.cpp`.

#### A4. Signaler les conteneurs STL illisibles à distance · P2 · S

**Problème.** En mémoire partagée, un `std::vector` n'est que trois pointeurs
du processus producteur. Les IHM affichent ces adresses comme des données.

**Proposition.** Marquer dans le modèle les types dont la lecture distante n'a
pas de sens (`truncated = "remote"`), les griser dans les IHM et `scry watch`,
et l'expliquer dans l'inspecteur. Distinct de B2 : en Python embarqué, même
processus, ces conteneurs sont lisibles.

#### A5. Offset des bases virtuelles · P3 · M

**Problème.** Une base virtuelle est signalée, pas placée.

**Proposition.** Pour l'objet complet, l'offset est fixe : le calculer en
compilant `static_cast<VBase*>(&obj)` dans un programme généré, comme pour A3.
Rare dans les interfaces de système observé, d'où P3.

---

### Axe B : Python embarqué, le cœur de l'usage pilotage

#### B1. Fonctions du header exposées en Python · P1 · M · **fait**

**Problème.** Un script peut positionner des variables, pas appeler
`reset()`, `set_mode(Mode)` ou `compute_trim(const Etat&)`. Aujourd'hui il faut
les ajouter à la main dans un module personnalisé.

**Proposition.** Collecter les fonctions libres des headers (castxml les donne,
comme les variables) et les méthodes publiques non virtuelles, puis générer
`m.def(...)` dans `register_functions`. Filtres `[pybind] functions` /
`hide_functions`. Signatures prises en charge d'abord : scalaires, enums,
références et pointeurs vers types liés, `const char*`, `std::string`. Le
reste est commenté dans le header généré, comme les membres non liés.

**Esquisse.** `model.Function` (nom qualifié, retour, arguments décrits par
des `Field`) ; `Introspector._root_functions` sur le modèle de
`_root_variables` ; surcharges gérées par `py::overload_cast`.

**Risque.** Fonctions déclarées dans le header mais absentes de l'édition de
liens : le module ne se lierait plus. Même remède que `inline_constructible` :
n'exposer que ce qui est défini (inline) ou ce qui est explicitement listé.

**Réussite.** `sut.app.reset()` et `sut.app.set_mode(sut.app.Mode.Vol)`
fonctionnent sans glue.

**Fait.** `model.Function`, `Argument` et `TypeRef` décrivent les fonctions
libres et les méthodes ; `TypeRef` garde à la fois l'écriture exacte du
compilateur, seule capable de lever une surcharge, et le type nu, qui dit ce
qu'il faut enregistrer. Les méthodes s'écrivent sur le `py::class_` de leur
classe, les fonctions libres dans `register_functions`, qui retrouve son
sous-module par son chemin (`detail::submodule`). `register_globals` passe
désormais en dernier dans `register_all` : il ferme le module, et poser une
fonction après lui serait refusé par son propre garde-fou.

Le risque d'édition de liens est traité comme prévu : seule une fonction
**définie** dans le header est liée, et un motif sans joker dans
`[pybind] functions` vaut autorisation explicite pour les autres — même
convention que « un motif sans joker garde aussi les types imbriqués » de C1.
Chaque refus est écrit en commentaire à sa place dans le header généré, avec sa
raison : variadique, virtuelle, non publique, type absent du module. Les
défauts d'arguments ne sont repris que s'ils se réécrivent sans risque
(littéral ou nom qualifié) ; au premier qui résiste, celui-là et les suivants
deviennent obligatoires, puisque C++ et pybind11 les veulent en queue.

Preuves : `tests/test_pybind_embed.py` appelle réellement méthodes, surcharges,
méthode statique, fonctions libres et namespace imbriqué depuis un Python
embarqué compilé par MSVC, et vérifie qu'une référence rendue est une vue
(`vue.__address__ == g_moteur.__address__`) ; `tests/test_pybind.py` couvre
l'émission, les refus, les filtres et le stub sans compiler.

#### B2. Vues Python sur `std::vector`, `std::string`, pointeur + taille · P1 · M · **fait**

**Problème.** Les bindings écartent tout conteneur STL. Or en Python
embarqué, même processus, un `std::vector<double>` est parfaitement lisible, et
souvent au cœur des interfaces (listes de waypoints, de capteurs).

**Proposition.**
- `std::vector<T>` numérique : vue numpy sur `data()`, taille relue à chaque
  accès ; `T` structure : séquence d'éléments par référence (le `ArrayView`
  existant, sur `data()`/`size()`).
- `std::string` : déjà en `str`, par copie ; garder.
- Paires pointeur + compteur (`Waypoint* wps; int nb_wps;`) : déclarées dans
  la config (`[pybind] spans = app::Plan::wps: nb_wps`), exposées comme un
  `std::vector`.

**Risque.** Une vue numpy gardée au-delà d'une réallocation du vector pointe
dans le vide. Remède : ne jamais mettre en cache la vue, la reconstruire à
chaque accès (coût ~100 ns), et le documenter.

**Fait.** `Field.container` et `Field.elem` décrivent le conteneur et son
élément. L'élément est lu sur le typedef `value_type` de la classe, et non
deviné en découpant `<...>` : c'est le compilateur qui répond, allocateur et
alias compris. Il est décrit **sans être placé** — un élément de vector n'a pas
d'offset dans la structure, et en inventer un serait un mensonge.

Le risque de vue pendante a été traité mieux que prévu pour le cas courant.
`VectorView` garde le **conteneur**, pas ses octets, et redemande `data()` et
`size()` à chaque indexation : un `push_back` du côté C++ ne laisse pas une vue
pendante, ce que `tests/test_pybind_embed.py` vérifie en appelant une fonction
C++ qui fait grandir le vector depuis le script, 40 fois, de quoi forcer des
réallocations. Le remède du brainstorm reste en vigueur là où il est inévitable,
les vues numpy et les spans, et c'est écrit dans le README.

Deux refus explicites, chacun commenté dans le header généré :
`std::vector<bool>`, spécialisation à champs de bits sans `data()`, et un
`std::vector` const d'agrégats — il n'y a qu'une classe de vue par type
d'élément, et la rendre laisserait écrire dedans. Le type C++ de la vue vient
du membre lui-même (`decltype`), jamais d'une réécriture de `std::vector<...>` :
une vue enregistrée pour un type voisin ne serait pas trouvée à l'exécution.

Les paires pointeur + compteur passent par `[pybind] spans`, une déclaration et
non une heuristique. Une déclaration qui ne désigne rien donne un commentaire,
pas un C++ qui ne compile pas : une faute de frappe dans `scry.ini` ne doit pas
casser le build de l'application.

#### B3. Rechargement à chaud des scripts · P1 · S · **fait**

**Problème.** Modifier un script impose de relancer le système observé.

**Proposition.** Dans `autotest_embed.h` et un hôte minimal générique :
surveiller la date des scripts, `importlib.reload` entre deux ticks, garder
l'état du module `sut` (il n'est que des vues). Commande `sut.reload()` en plus.

**Fait.** Mode veille : `Runner(watch=True)` et `HostConfig::watch`. Le runner
ne se déclare plus terminé, il compare la date et la taille des `test_*.py`
tous les `watch_every` cycles et repart d'une passe neuve dès qu'un seul
change. `Host::reload()` force la même chose tout de suite, pour la brancher
sur autre chose qu'une horloge : une touche, une commande réseau.

Trois décisions à retenir. **`tick()` ne rend jamais `false` en veille**, sinon
l'application s'arrêterait avant d'avoir pu recharger quoi que ce soit. **Un
scénario en cours est abandonné** : sa coroutine tient des fonctions de
l'ancien module, et la reprendre exécuterait du code disparu. **Les résultats
sont remplacés et non cumulés**, le rapport JUnit étant réécrit à chaque passe,
car ceux de la passe précédente décrivent du code qui n'existe plus.

Plutôt qu'`importlib.reload`, le rechargement purge les modules
`autotest_scenarios.*` et relit le dossier : un fichier **ajouté ou supprimé**
est alors vu, ce qu'un `reload` ne verrait pas. Limite assumée et documentée :
un module d'aide importé sous son propre nom n'est pas relu.

L'idée d'une commande `sut.reload()` a été écartée : `sut` est généré et n'a pas
à porter de plomberie de runtime. C'est l'hôte qui expose `reload()`.

**Preuve.** Neuf tests dans `autotest/tests/test_runner.py`, et un essai sur la
vraie démo compilée par MSVC : passe 1 verte, fichier modifié pendant que
l'application tourne, passe 2 rouge avec le nouveau code, le compteur de cycles
passant de 3 à 102 sans que le processus ait été relancé.

#### B4. Vue numpy structurée d'une struct entière · P2 · M

**Problème.** Un accès par attribut coûte ~200 ns. Pour lire 200 valeurs par
cycle, c'est 40 µs, encore acceptable, mais pas pour des traitements vectorisés.

**Proposition.** Générer depuis le modèle un `numpy.dtype` à offsets explicites
(noms, formats, offsets, itemsize = sizeof) et exposer `obj.as_record()`, vue
numpy sans copie de la struct. Un tableau de structs devient un tableau
structuré : `plan.legs.as_record()["altitude"]` lit 16 valeurs en un appel.

**Risque.** Champs de bits et types non POD : exclus du dtype, avec leurs
octets en champ opaque.

#### B5. Budget de temps par tick et profilage · P2 · S · **fait**

**Problème.** Un script trop lent décale le cycle de 20 ms. `tick_budget_ms`
compte les dépassements, sans dire où part le temps.

**Proposition.** Histogramme des durées de tick dans le rapport, pire cas,
et, sur dépassement, un échantillon `cProfile` du tick fautif. Option pour
couper un scénario qui dépasse N fois.

**Fait.** `TickStats` par scénario : histogramme à bornes fixes, moyenne, pire
cas et son cycle. Bornes fixes et non liste des durées, car un scénario de cent
mille cycles ne doit pas peser des centaines de kilooctets dans un processus
temps réel. Mesuré **avec ou sans budget** : l'histogramme dit où part le
temps, ce qu'aucun compteur de dépassements ne saurait faire.

La démo le montre du premier coup : quinze ticks, quatorze sous 0,1 ms et un
seul à 39 ms. `slow_ticks: 1` seul n'aurait pas distingué ce profil d'un
scénario lent de bout en bout.

`profile_slow` échantillonne avec `cProfile` le tick **qui suit** le
dépassement, pas le fautif : on ne peut pas profiler le passé, et le suivant
exécute presque toujours le même code. Une fois par scénario, rien du tout si
rien ne déborde. Limite assumée et écrite : un dépassement sur le dernier tick
d'un scénario ne donne pas de profil.

`max_slow_ticks` lève `TickBudgetExceeded` dans le scénario, qui échoue comme
sur n'importe quelle assertion. Le tick est imputé au scénario qui tournait à
son début, pour qu'un scénario qui démarre n'hérite pas du coût du précédent.

Le rapport JUnit porte `tick_mean_ms`, `tick_worst_ms` et `tick_worst_cycle` en
propriétés, l'histogramme et le profil en `system-out`. Huit tests.

#### B6. Mode lecture seule et liste blanche d'écriture · P2 · S · **fait**

**Problème.** Un script peut écrire n'importe quelle variable exposée, y
compris des sorties du modèle de vol qu'il ne devrait qu'observer.

**Proposition.** `[pybind] writable = app::inputs::*` : tout le reste est
généré sans setter. Un mode `--read-only` pour les scripts d'observation.

**Fait.** `[pybind] writable` et `read_only`, plus l'option
`scry gen --pybind --read-only` qui ferme tout sans toucher au fichier de
configuration. Les motifs portent sur le nom qualifié d'une variable globale ou
sur `Classe::membre`, avec la même règle du motif sans joker que C1 et B1.

La fermeture n'est pas cosmétique. Au-delà du setter retiré, la **vue numpy
d'un tableau est marquée non inscriptible** : sans cela un script écrirait à
travers elle et la liste blanche ne vaudrait rien. En lecture seule complète,
les vues de tableaux et de vecteurs perdent aussi `__setitem__`, remplacer un
élément entier étant une écriture comme une autre.

**Limite assumée, et c'est la seule décision de conception qui compte ici : la
granularité est le TYPE et son membre, jamais un chemin.** Il n'y a qu'un
`py::class_` par type C++ ; si `a` et `b` sont du même type, on ne peut pas
rendre `a.x` inscriptible et `b.x` en lecture seule. C'est écrit dans le README
et dans `scry.ini.example` plutôt que caché.

**Preuve.** Dix tests purs, et un **second module compilé** dans
`tests/test_pybind_embed.py` avec `writable = cases::Sample::from;
cases::g_speed` : à l'exécution sous MSVC, les deux écritures autorisées
passent, et dix autres sont refusées — scalaire, enum, champ de bits, `char[N]`,
tableau, vue numpy, chaîne globale, tableau global, namespace imbriqué, membre
d'un élément de vecteur. Le test vérifie ensuite dans les octets que rien n'a
bougé là où l'écriture était refusée.

#### B7. Enregistrement et rejeu d'un vol · P2 · L

> **Hors périmètre Scry** : relève de RAVEN, voir
> [ARCHITECTURE_BRIQUES.md](ARCHITECTURE_BRIQUES.md). Scry fournit la
> description et la glue ; l'enregistrement sans perte et le rejeu temps réel
> sont ailleurs.

**Problème.** Reproduire un défaut vu en séance demande de refaire le vol.

**Proposition.** Enregistrer à chaque tick les octets des variables
sélectionnées (le modèle donne tailles et offsets), dans un fichier
append-only horodaté avec l'empreinte `layout_hash`. Rejeu : réinjecter les
entrées cycle par cycle et comparer les sorties ; relecture dans l'IHM avec
une barre de temps.

**Risque.** Volume : 4 Ko × 50 Hz = 200 Ko/s, ~720 Mo/h ; prévoir une
sélection fine et une compression.

#### B8. Métadonnées tirées des commentaires : unités et bornes · P2 · M

**Problème.** Les commentaires sont déjà lus (docstrings). Ils portent souvent
unités et plages : `double altitude; // [ft] 0..60000`.

**Proposition.** Reconnaître une convention légère (`[unité]`, `min..max`)
dans `parsing/comments.py`, la stocker dans le modèle, et l'exploiter :
unités affichées dans les IHM, bornes vérifiées par `expect(...).in_range()`
et par un avertissement quand un script écrit hors plage.

#### B9. Autotest : couverture et fuzzing borné · P3 · M

**Proposition.** Rapport des variables lues et écrites par la suite de
scénarios, pour repérer les interfaces jamais testées. Générateur d'entrées
aléatoires dans les bornes de B8, avec invariants vérifiés à chaque cycle.

---

### Axe C : observation et outillage

#### C1. Filtrage des types · P1 · S · **fait**

**Problème.** Sur un header réel (et ce qu'il inclut), des centaines de types
apparaissent. Les IHM, `scry dump` et le code généré deviennent illisibles.

**Proposition.** `[introspection] include_types` / `exclude_types` : motifs sur
le nom qualifié, appliqués après parsing dans `Introspector.parse`, donc
partagés par toutes les commandes. Dans l'IHM, filtre par namespace
mémorisé dans `scry.ini`. Même syntaxe que `[pybind] expose`.

**Fait.** Motifs en configuration et en options `-t` / `-x`, `exclude`
l'emportant sur `include` ; un motif sans joker garde les types imbriqués de
celui qu'il nomme. `scry dump` annonce le nombre de types écartés, et
`-v` les nomme. Dans l'IHM, le filtre d'affichage de la liste vient de
`[ui] type_filter` : il ne retire rien du modèle, contrairement aux deux
autres, ce que dit l'infobulle.

#### C2. Édition des valeurs dans les IHM · P2 · S

**Proposition.** `ImGui::InputScalar` sur les feuilles lisibles quand la source
est inscriptible (instance locale, et mémoire partagée si l'on ajoute un
canal de commande). Confirmation explicite : écrire dans un processus vivant
n'est pas anodin. En mémoire partagée, un segment « commandes » écrit par
l'IHM et appliqué par le producteur entre deux cycles, pour respecter le
seqlock à un seul écrivain.

#### C3. Courbes live · P2 · M

**Proposition.** Clic droit sur une valeur, « tracer » : historique glissant
dans le visualiseur natif (ImPlot) et l'IHM Python. Avec B7, tracé d'un vol
enregistré.

#### C4. Points de surveillance · P2 · S

**Proposition.** `scry watch --when "obj.phase == Descent and obj.alt < 500"` :
alerte, capture des octets, ou arrêt de l'enregistrement. Les expressions
s'évaluent sur les valeurs décodées.

#### C5. Transport réseau · P3 · M

> **Hors périmètre Scry** : relève de RAVEN, voir
> [ARCHITECTURE_BRIQUES.md](ARCHITECTURE_BRIQUES.md) et l'étude
> [ETUDE_SOURCES.md](ETUDE_SOURCES.md).

**Problème.** La mémoire partagée impose la même machine.

**Proposition.** Même en-tête et même charge que `scry_shm.h`, envoyés en UDP ;
un `UdpSource` côté lecteurs. La séquence du seqlock devient un numéro de
paquet. Utile pour observer un système depuis un autre poste.

#### C6. Conseiller de layout · P3 · S

**Proposition.** `scry dump --advise` : pour chaque struct, l'ordre des membres
qui minimise le padding et les octets récupérables. Informatif (on ne modifie
pas un header tiers), utile pour ses propres interfaces.

---

### Axe D : modèle et parsing

#### D1. Instanciations de templates déclarées dans la config · P2 · S

**Problème.** Un template n'existe dans l'AST que s'il est instancié. Un
`RingBuffer<Sample, 64>` utilisé seulement dans un `.cpp` est invisible.

**Proposition.** `[introspection] instantiate = RingBuffer<Sample, 64>; …` :
Scry génère un header temporaire qui inclut les sources et déclare
`template struct …;`, puis le parse en plus.

#### D2. Cibles 32 bits et big-endian · P3 · M · **en partie**

**Fait** (6 déc. 2026) : `scry raven --endian big` (ou `[raven] endian`) écrit
la ligne `endian big` du `.rvndesc`, et Vigie lit, force et écrit alors les
nombres gros-boutistes. Le reste ci-dessous (décodage Python de Scry, taille
des pointeurs) n'est pas fait.

**Problème.** Le décodage Python suppose little-endian (`runtime/memory.py`,
`runtime/shm.py`) et la taille des pointeurs de l'hôte.

**Proposition.** Endianness et taille de pointeur dans la plateforme du modèle
(déjà exportée par `scry json`), utilisées par le décodage. À faire seulement
si une cible embarquée l'exige.

#### D3. Diff d'ABI : renommages et déplacements · P3 · S

**Proposition.** Dans `scry diff`, rapprocher un membre supprimé et un membre
ajouté de même type et même offset (« renommé ? »), et regrouper les décalages
en cascade derrière leur cause (« `drapeaux` inséré, 12 membres décalés de 8 »).

#### D4. Schéma JSON versionné · P3 · S

**Proposition.** Publier le schéma de `scry json` (format `scry-model`,
version 1) pour les outils tiers, et tester sa rétrocompatibilité.

---

#### D5. Glue pour RAVEN · P2 · M · **fait autrement**

RAVEN est devenu le noyau de Vigie (dépôt à part) ; la glue a pris la forme
du descripteur `.rvndesc` que `scry raven` écrit (canaux, champs, champs de
bits, énumérations, endianness). La fiche d'origine reste pour l'historique.

**Problème.** RAVEN ne parse pas de headers : il lui faut une
description compilée de ce qu'il doit lire.

**Proposition.** Générer, depuis le modèle, des tables C++ : pour une mémoire
contiguë, les canaux `{nom, offset, taille, layout_hash}` d'une struct racine ;
pour une mémoire dispersée, les adresses `{nom, &variable, sizeof,
layout_hash}` résolues par l'éditeur de liens, comme les bindings Python le
font déjà. Détail dans [ARCHITECTURE_BRIQUES.md](ARCHITECTURE_BRIQUES.md), § 2
et § 5.

### Axe E : adoption et intégration

#### E1. Cache de parsing par défaut, mesuré · P1 · S · **fait**

**Fait** (6 déc. 2026) :
- cache actif sans ligne `cache` dans `scry.ini` (`.scry_cache/`), coupé par
  `cache = off` ;
- clé qui ajoute la taille et la date de castxml à ce qu'elle avait déjà
  (compilateur, options, `INCLUDE`, signature de chaque fichier inclus) ;
- `scry cache [--clear]` ;
- en `-v`, le fichier de cache, et le temps et l'origine (cache ou castxml) de
  chaque header ;
- le message « Loading cache file » de pygccxml n'est plus affiché.

Mesuré sous Windows (cl) sur `test_structs_complexe.h` : 1,24 s à froid, 0,07 s
avec le cache (2,98 s et 1,73 s pour la commande entière, démarrage de Python
compris). Limite héritée de pygccxml : une écriture du cache garde seulement
les headers lus pendant cette commande.

**Constat.** 9,3 s à froid contre 0,49 s avec le cache, sur un header qui tire
la STL. Le cache existe (`[paths] cache`) mais son gain n'est ni documenté ni
garanti par défaut.

**Proposition.** Cache activé par défaut, clé qui inclut déjà compilateur,
options et `INCLUDE` ; `scry cache --clear` ; temps affichés en `-v`. Avec
C1, les deux leviers qui rendent Scry utilisable sur un gros projet.

#### E2. Bindings découpés en plusieurs unités de compilation · P2 · M

**Constat.** ~20 s de compilation pour le module d'un seul header ; sur un
vrai projet, un header monolithique devient le goulot du build.

**Proposition.** Un `register_types_<namespace>.cpp` par namespace, compilables
en parallèle, et un fichier de registre ; régénération incrémentale (ne
réécrire un fichier que si son contenu change, pour ne pas relancer la
compilation).

#### E3. Paquet installable · P2 · S

**Proposition.** Wheel publiée (index interne), `castxml` en dépendance pip
(c'est ce qui a été utilisé en CI Linux), extra `[pybind]`. Supprime la
moitié de la section installation.

#### E4. Intégration CMake de première classe · P2 · M

**Proposition.** Un module `ScryConfig.cmake` : `scry_generate(TARGET app
HEADERS … PYBIND ON)` ajoute la génération comme étape de build dépendante des
headers, les `static_assert` à la cible, et le module embarqué en option. Plus
besoin de lancer `scry gen` à la main.

---

### Axe F : dette technique

#### F1. Nettoyage · P1 · S · **fait**

Fait le 6 déc. 2026 : `SharedMemorySource` retiré, lint corrigé, `autotest/`
dans le périmètre de `ruff check .` (`pyproject.toml`), README remis à jour
(commandes, état, arborescence, § 9).

Ce qui était prévu :

- supprimer `SharedMemorySource` de `runtime/memory.py`, remplacé par
  `runtime/shm.py` ;
- corriger le lint restant (`E741` dans `codegen/pybind.py`, imports
  inutiles dans `autotest/`) et ajouter `autotest/` au périmètre de `ruff` ;
- réécrire la section 9 du README pour renvoyer à ce document.

#### F2. Découpage des gros modules · P3 · M

`parsing/introspect.py` (878 lignes) mêle lecture, racines, variables,
héritage et constructibilité ; `codegen/pybind.py` (846 lignes) mêle noms,
découverte, membres et stub. Les découper suivant ces lignes, sans changer
leur API, quand une des pistes B1, B2 ou D1 les touchera.

---

## 6. Feuille de route proposée

| Phase | Contenu | Durée indicative |
|---|---|---|
| **1. Fiabiliser** | ~~A1~~, ~~A2~~, ~~F1~~, ~~E1~~, ~~C1~~ | **faite** |
| **2. Piloter un système observé** | ~~B1~~, ~~B2~~, ~~B3~~, ~~B5~~, ~~B6~~ | **faite** |
| **3. Exploiter les séances** | B7, B8, C2, C3, C4, E2, E4 | 4 à 6 semaines |
| **4. Opportuniste** | ~~A3~~, A4, A5, B4, B9, C5, C6, D1 à D4, E3, F2 | au fil des besoins |

La **phase 1 est faite** : la CI (A1), qui était la pièce qui comptait, et le cache de parsing par défaut (E1) :
A2 a montré que la cible Windows tient, mais rien ne le vérifiera plus si
personne ne relance la suite à la main. La **phase 2 est faite** : un script
embarqué appelle les fonctions du header, lit les conteneurs STL, n'écrit que
là où on l'y autorise, sait où part son temps, et se recharge sans relancer le
système observé. La suite utile est donc du côté de Vigie (`scry raven`, routes du
dispatch générées depuis la configuration), ou de la phase 3.

---

## 7. Idées écartées

| Idée | Pourquoi non |
|---|---|
| Module Python autonome qui lit l'application par IPC | contraire au besoin : copies et latence ; le Python embarqué couvre l'usage, la mémoire partagée couvre l'observation |
| Réflexion par macros dans les headers | Scry existe précisément pour ne pas toucher aux headers |
| Reconstruire des objets polymorphes par `memcpy` | la vtable serait celle d'un autre processus ; la lecture par offset reste la bonne voie |
| Remplacer castxml par libclang directement | castxml reproduit déjà les règles MSVC ; coût élevé pour un gain incertain |

---

## 8. Annexe : mesures

| Mesure | Valeur | Conditions |
|---|---|---|
| Parsing à froid | 9,3 s | `test_structs_complexe.h`, castxml 0.4.5, sans cache |
| Parsing avec cache | 0,49 s | même header, cache pygccxml |
| Parsing, 6 déc. 2026 | 1,24 s à froid, 0,07 s avec cache | même header, Windows, cl, castxml de Windows, cache par défaut (E1) |
| Parsing petit header | 0,97 s | `test_structs_simple.h`, sans cache |
| Code généré | 735 lignes (ImGui), 743 lignes (pybind) | `test_structs_complexe.h` |
| Compilation d'un module pybind | ~20 s | g++ -O1, un header |
| Accès Python | 60 à 420 ns ; ~4 µs par cycle type | g++ -O2, Python 3.11 |
| Tests | 266, puis 361 (6 déc. 2026) | Linux, castxml, g++, Dear ImGui, libpython ; Windows, cl |
