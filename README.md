# Scry

[![ci](https://github.com/benhizia/scry/actions/workflows/ci.yml/badge.svg)](https://github.com/benhizia/scry/actions/workflows/ci.yml)

Introspection C++ automatique à partir de headers tiers **non modifiables**.

Scry lit un `.h` fourni par un tiers ou issu d'une bibliothèque précompilée,
en extrait la structure réelle des types avec offsets, tailles et alignements,
puis génère le C++ capable de relire ces mêmes données en mémoire. Aucune macro
à insérer, aucune annotation, aucune modification du header source.

Chaîne technique : **castxml** produit un AST XML à partir du header, en
utilisant la même ABI que le compilateur cible. **pygccxml** expose cet AST en
Python. **Jinja** génère le C++ à partir du modèle extrait.

Ce qu'il en fait : un visualiseur de mémoire live (mémoire partagée), un
Python embarqué qui pilote l'application par ses propres types, et les
descripteurs `.rvndesc` qui disent à **Vigie** (dépôt à part : capture,
relais réseau, enregistrement et rejeu) comment lire les messages. Scry lit
les headers ; Vigie n'en lit jamais.

Ce document sert de point d'entrée pour reprendre le projet, humain ou agent.
Pour le fonctionnement de l'environnement Python lui-même, voir
`DEVELOPPEMENT.md`.

---

## 1. Installation et premier lancement

Sous Windows, le plus simple est de double-cliquer `scry_console.bat`. Au
premier lancement il crée `.venv`, installe les dépendances et copie
`scry.ini.example`. Aux lancements suivants il se contente d'activer le venv :
pip n'est relancé que si `pyproject.toml` a changé. La console reste ouverte ;
`aide` y liste les commandes, `tests` lance les tests. `scry_tests.bat` fait la
même préparation, lance pytest et laisse lui aussi la console ouverte.
`scry_viewer.bat` compile le header généré dans un exécutable ImGui natif et le
lance. Il lui faut les sources C++ de Dear ImGui (1.92 minimum) dans
`third_party/imgui`, et rien n'est téléchargé sans demande. Deux façons de les
obtenir :

- les déposer à la main : voir [third_party/README.md](third_party/README.md) ;
- lancer une fois `scry_viewer.bat --fetch-imgui`, qui fait un `git clone`.

S'il manque quoi que ce soit, le visualiseur s'arrête et affiche la marche à
suivre.
Le détail du déploiement est en commentaire en tête de chaque script.

### Les deux IHM

`scry ui`, l'IHM Python, montre ce que Scry a compris des headers. Elle occupe
toute la fenêtre, en trois colonnes à séparateurs déplaçables :

- **Structures** : sizeof et padding de chacune.
- **Membres** : une carte mémoire de sizeof octets, où le padding est hachuré
  en orange, puis un tree-table. L'arbre est dans la première colonne, et les
  trous de padding sont des lignes à leur offset. Un tableau s'ouvre sur ses
  éléments, chacun à son offset. Une unité en tête de commentaire (`[m/s]`) a sa
  colonne.
- **Inspecteur** : chemin d'accès, offsets absolu et relatif, bits, pas,
  valeurs d'enum, `offsetof` et lecture C++ copiables, octets bruts.

`scry viewer --run` montre ce que le compilateur en fait : les mêmes lignes,
dessinées par les fonctions générées. En mode « motif de démo », les deux IHM
lisent exactement les mêmes octets et doivent afficher les mêmes valeurs. Seule
l'IHM Python montre celles des tableaux de scalaires (`float[4]`). Elles ont la
même palette : le violet désigne la sélection, l'orange n'est que du padding.

L'équivalent manuel :

```
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[ui]"
copy scry.ini.example scry.ini
scry check
```

Les guillemets autour de `".[ui]"` ne sont pas facultatifs hors de PowerShell :
bash et zsh interprètent les crochets comme un motif de nom de fichier.

`scry.ini` n'est pas versionné : il contient des chemins propres au poste. Le
dépôt fournit `scry.ini.example`, à copier puis renseigner — au minimum
`[paths] castxml` si castxml n'est pas dans le `PATH`. Sans aucun `scry.ini`,
Scry démarre sur ses valeurs par défaut et cherche castxml dans le `PATH`.

`pip install -e .` installe le paquet en mode éditable : le code n'est pas
copié, le venv pointe sur `src/scry/`. Toute modification est prise en compte
immédiatement, sans réinstaller.

L'extra `[ui]` ajoute imgui-bundle, GLFW, PyOpenGL et numpy. La chaîne d'introspection et la
génération fonctionnent sans, ce qui permet d'utiliser Scry en CI ou sur une
machine sans OpenGL.

Python : 3.9 ou plus. L'IHM Python (`scry ui`) demande Python 3.11 au moins,
comme imgui-bundle, qui fournit des roues pour Windows, Linux et macOS : rien à
compiler. Avant 3.11, l'extra `[ui]` s'installe vide et `scry ui` le dit ; tout
le reste, dont le visualiseur C++ natif (`scry viewer`), fonctionne. La CI teste
3.9, 3.11 et 3.13.

---

## 2. Commandes

```
scry check               vérifie Visual Studio, castxml, vcvars
scry dump                affiche l'arbre avec offsets et tailles
scry gen                 écrit introspection, abi_checks et read.generated.h dans Generated/
scry json modele.json    exporte le modèle, plateforme comprise
scry diff ref.json       compare au modèle de référence, code 1 si l'ABI a changé
scry ui                  visualiseur ImGui
scry verify              compile les assertions ABI (cl, g++ ou clang++), pour chaque profil de build
scry audit DOSSIER       confronte tous les headers d'un projet au compilateur
scry viewer --run        compile et lance le visualiseur C++ natif (ImGui, DirectX 11)
scry producer --run      compile et lance le producteur de démo en mémoire partagée
scry watch               affiche en continu les valeurs publiées dans un canal
scry gen --pybind        ajoute les bindings pybind11 : types, variables, fonctions, module embarqué
scry raven               écrit le descripteur .rvndesc d'un canal pour Vigie (--endian big au besoin)
scry cache [--clear]     où est le cache de parsing, ce qu'il pèse ; --clear le vide
```

Options communes : `-H / --header` cible un autre header, `-c / --config` un
autre fichier de configuration, `-t / --type` et `-x / --exclude-type` filtrent
les types.

### Contrôler tous les headers d'un projet

```
scry audit X:\MonProjet --std c++20
```

Chaque header est lu par castxml, puis ses assertions sont compilées par le vrai
compilateur. Il a un et un seul de ces états :

| État | Sens |
|---|---|
| confirmé | les assertions compilent : Scry et le compilateur sont d'accord |
| refusé | une assertion échoue : autres options de build que celles du modèle, ou bug de Scry |
| non compilable | castxml l'a lu, mais le compilateur refuse le header lui-même |
| pas lu | castxml n'a pas pu le compiler ; la raison est donnée |
| sans structure | lu, rien à vérifier |

Un include introuvable est cherché dans les dossiers audités ; s'il n'y a qu'un
candidat, son dossier est ajouté, et rappelé à la fin pour `[castxml]
include_paths`. `-I` en ajoute à la main (ImGui, Qt…). Les dossiers `third_party`,
`build`, `generated` et cachés sont ignorés. Les options de build sont celles du
modèle (`[castxml] cl_flags`) : pour comparer release et debug, `scry verify`.
Code de retour : 1 s'il reste un header refusé, non compilable ou pas lu.

### Filtrer les types

Un header tiers, avec tout ce qu'il inclut, apporte des centaines de types.
Le filtre s'applique dans le parsing, donc **toutes** les commandes en
héritent : ce qui est écarté n'est ni affiché, ni exporté, ni généré.

```
scry dump -t "app::*" -x "*::detail::*"      # motifs glob sur le nom qualifié
```

Les mêmes motifs se figent dans `scry.ini`, en `[introspection] include_types`
et `exclude_types` ; `exclude` l'emporte toujours sur `include`. Un motif sans
joker garde aussi les types imbriqués de celui qu'il nomme : `-t app::Etat`
conserve `app::Etat::Interne`.

Dans l'IHM, le champ au-dessus de la liste des structures filtre **l'affichage**
seulement, par texte ou par motif ; sa valeur de départ est `[ui] type_filter`.
Le compteur affiche alors `(visibles / total)`.

`python -m scry <commande>` fait exactement la même chose sans dépendre du
script d'entrée, utile si le venv n'est pas activé ou pour un appel depuis un
autre outil.

`scry check` est le chemin de diagnostic à privilégier : il valide toute la
chaîne sans dépendre d'OpenGL ni d'ImGui, donc il isole un problème de
toolchain d'un problème de rendu.

---

## 3. État actuel

Fonctionnel et validé de bout en bout :

- parsing d'un header, extraction des structures de premier niveau ;
- descente récursive dans les types imbriqués, avec offsets absolus et relatifs ;
- gestion des tableaux, tableaux de structures, unions, structs anonymes,
  champs de bits, pointeurs, enums, membres statiques, types incomplets ;
- garde-fou anti-cycle et limite de profondeur ;
- calcul du padding par fusion d'intervalles ;
- visualiseur ImGui arbre + tableau, avec colonne de valeurs décodées ;
- génération d'un header C++ d'introspection, avec assertions d'ABI ;
- CLI sans OpenGL pour le debug et l'intégration en CI ;
- configuration centralisée, aucun chemin en dur dans le code ;
- héritage : chaque base est un nœud à son offset réel, membres hérités en
  enfants, héritage multiple et bases vides compris, bases virtuelles
  signalées ;
- commentaires de documentation des membres et des structures, relus dans le
  header (voir plus bas).

Le C++ généré a été compilé avec `-std=c++17 -Wall -Wextra` : il compile sans
avertissement et les `static_assert` passent contre le layout réel du
compilateur.

Lecture live : un producteur C++ publie dans un canal de mémoire partagée
(protocole seqlock, `scry_shm.h`), et `scry watch`, l'IHM Python et le
visualiseur natif le décodent par offset. Voir § 7 ter.

Comparaison d'ABI entre deux livraisons d'un header : `scry diff`, voir
§ 7 bis.

Descripteurs pour Vigie : `scry raven` écrit le `.rvndesc` (canaux, champs,
champs de bits, énumérations, unités, endianness), que Vigie lit sans headers.
Chaque chemin de champ est non vide et unique dans son canal : un membre s'écrit
comme en C++ (`pos.x`), et les nœuds sans nom reçoivent un segment synthétique
(`<union@8>`, `<struct@8>`, `<base:ns::Base>`). Une enum à type sous-jacent non
signé a la nature `uint` et porte son enum. Le format complet est dans la
docstring de `src/scry/codegen/raven.py`.

CI (`.github/workflows/ci.yml`) : lint et suite complète sous Linux (g++) et
Windows (cl), avec le vrai castxml, à chaque PR.

Le plan de développement est clos : voir § 9 pour ce qui est fait, passé à Vigie
ou abandonné.

---

## 4. Structure

```
pyproject.toml              métadonnées, dépendances, point d'entrée
docs/                       présentation PowerPoint de Scry (19 diapos, notes comprises)
scry.ini.example            modèle de paramétrage, à copier en scry.ini
scry_console.bat            console prête à l'emploi, déploie le venv au besoin
scry_tests.bat              même préparation, puis pytest
scry_viewer.bat             même préparation, puis compile et lance le visualiseur C++
third_party/README.md       où déposer les sources de Dear ImGui
third_party/imgui/          Dear ImGui, à la main ou via --fetch-imgui (non versionné)
build/viewer/               scry_viewer.exe et ses objets (non versionné)
autotest/                   autotest Python embarqué, séparé du paquet Scry
  python/autotest/          runtime des scénarios (Runner, cycles, until, expect)
  cpp/autotest_embed.h      interpréteur embarqué, un tick() par cycle
  demo/                     application legacy factice (CMake) et scénarios
  run_demo.bat              génère, construit et lance la démo
scry.ini                    paramétrage local, non versionné
README.md
DEVELOPPEMENT.md            environnement Python, packaging, publication
Data/                       headers d'essai
Data/corpus/                corpus rejoué par tests/test_corpus.py, voir son README
Generated/                  sortie, non versionnée
tests/                      tests du modèle, sans castxml ni MSVC, plus
                            test_corpus.py et test_verify_reel.py qui sautent
                            sans castxml ni g++
src/
  scry/
    __init__.py
    __main__.py             python -m scry
    cli.py                  point d'entrée console
    diff.py                 export JSON avec plateforme, comparaison de modèles
    config.py               chargement de scry.ini, surcharges par variables d'env
    model.py                modèle intermédiaire : Struct, Field. Zéro dépendance.
    parsing/
      introspect.py         pygccxml -> modèle. Seul module qui importe pygccxml.
      msvc_cxx20.h          ce que la STL demande à cl en C++20, pour castxml
      msvc_env.py           détection de Visual Studio, chargement de vcvars
      castxml_bases.py      offsets des classes de base, que pygccxml ne lit pas
      comments.py           commentaires de documentation relus dans le source
    verify.py               scry verify : compile les assertions ABI, par profil de build
    codegen/
      generator.py          contexte Jinja et écriture du header généré
      pybind.py             bindings pybind11 (types, variables, fonctions, vues)
      raven.py              descripteur .rvndesc pour Vigie (scry raven)
      templates/
        introspection.h.j2  template du C++ d'introspection
        abi_checks.h.j2     assertions d'ABI seules
        read.h.j2           fonctions de lecture par offset, sans ImGui
        producer.cpp.j2     producteur de démo
        pybind.h.j2         module embarqué
    producer.py             producteur de démo en mémoire partagée : génération, compilation
    runtime/
      memory.py             décodage de valeurs par offset, sur une source d'octets
      scry_shm.h            protocole de mémoire partagée, côté C++ (seqlock)
      shm.py                lecteur Python du même protocole
      watch.py              scry watch : les valeurs d'un canal, en console
    ui/
      app.py                fenêtre et panneaux (imgui-bundle, GLFW)
      theme.py              couleurs, polices, espacements : toute l'identité visuelle
      fonts/                Inter et JetBrains Mono, avec leurs licences OFL
      tree.py               arbre d'affichage construit depuis le modèle
      render.py             rendu arbre + tableau
      inspector.py          inspecteur : ce que le modèle sait du nœud choisi
    viewer/
      build.py              compilation du visualiseur natif
      scry_viewer.cpp       visualiseur C++ (ImGui, DirectX 11)
```

Le découpage suit les responsabilités. `parsing` est la seule zone qui connaît
pygccxml, `runtime` la seule qui touche à la mémoire, `ui` la seule qui importe
ImGui. Cette frontière est ce qui rend le projet maintenable, et elle est
maintenant visible dans l'arborescence.

### Décision d'architecture centrale

La version initiale promenait des déclarations pygccxml dans toute
l'application. Chaque consommateur devait donc connaître l'API du parseur et en
subir les cas particuliers, ce qui produisait des erreurs du type
`'class_t' object has no attribute 'decl_type'` : le code supposait que tout
membre d'une classe est une donnée, alors qu'une struct imbriquée apparaît dans
la même liste de membres.

Il existe maintenant un **modèle intermédiaire**. `parsing/introspect.py` est le
seul module qui importe pygccxml. Il produit des dataclasses plates, sans
référence au parseur, sérialisables en JSON et testables sans castxml. L'UI, le
générateur Jinja et le futur lecteur SHM consomment tous ce même modèle.

Conséquence pratique pour qui reprend le projet : **toute correction liée au
parsing va dans `parsing/introspect.py`, jamais ailleurs**. Si un autre module a
besoin d'importer pygccxml, c'est le signe que le modèle est incomplet et qu'il
faut l'enrichir plutôt que contourner.

### Héritage

Chaque classe de base publique non vide devient un `Field` de nature `base`,
placé à son offset réel dans la dérivée, ses membres en enfants. Les membres
hérités gardent le chemin de la dérivée (`obj.membre`), comme en C++. Une
base vide est omise (optimisation de base vide : 0 octet). Une base
virtuelle est signalée sans être placée, son offset n'étant pas constant.
Une base polymorphe affiche son `vptr` à son propre offset 0.

Le header ABI vérifie aussi `offsetof(Dérivée, membre_hérité)` pour les
membres publics des bases publiques non virtuelles, ce qui valide l'offset de
chaque base contre le compilateur. Un nom masqué ou hérité deux fois est
écarté comme ambigu. `[codegen] abi_inherited = false` retire ces assertions,
par exemple si un compilateur les refusait.

`[introspection] include_bases = false` revient à l'ancien comportement.

### Invariant qui prépare la suite

Chaque `Field` porte à la fois :

- `offset`, relatif au parent immédiat ;
- `abs_offset`, absolu depuis le début de la structure racine.

Le premier sert au code C++ généré, qui utilise des pointeurs de base locaux et
peut ainsi boucler sur un tableau de structures avec un simple stride. Le
second sert à l'UI et au futur lecteur mémoire, qui n'ont besoin que d'un
pointeur de base et d'un offset.

### Ressources embarquées

Les templates Jinja voyagent avec le paquet et sont résolus via
`importlib.resources`, jamais par rapport au répertoire courant :

```python
from importlib.resources import files
templates_dir = files("scry.codegen") / "templates"
```

C'est ce qui permet de lancer `scry gen` depuis n'importe quel répertoire, et de
faire fonctionner le paquet une fois installé depuis un wheel. La déclaration
`[tool.setuptools.package-data]` du `pyproject.toml` est ce qui les inclut dans
la distribution ; sans elle, la génération échoue après installation alors
qu'elle marchait en développement.

---

## 5. Configuration

`scry.ini` est copié depuis `scry.ini.example` et renseigné une fois par
poste. Il n'est pas versionné. Toute valeur est surchargeable par
une variable d'environnement `SCRY_<SECTION>_<CLÉ>`, par exemple
`SCRY_CASTXML_TOOLSET=14.38`.

Sections : `[paths]` pour castxml, header, sortie et cache ; `[castxml]` pour
compilateur, toolset, host, architecture, standard, includes et macros ;
`[introspection]` pour profondeur, suivi des pointeurs, membres non publics et
statiques ; `[codegen]` pour le namespace C++ et les assertions ABI.

**Cache de parsing**, actif par défaut : `.scry_cache/` à côté du `scry.ini`
(ou dans le dossier courant sans `scry.ini`). Il évite de relancer castxml
quand rien n'a changé : ni le header, ni aucun fichier qu'il inclut, ni
compilateur, options, `INCLUDE` ou castxml. Un fichier par jeu d'options.
`cache = off` le coupe, un chemin le déplace ; `scry cache` dit où il est et
ce qu'il pèse, `scry cache --clear` le vide ; `-v` donne le temps et
l'origine (cache ou castxml) de chaque header. Mesuré sur
`test_structs_complexe.h` (STL, cl) : 1,24 s à froid, 0,07 s avec le cache.

### Environnement Windows

Deux écueils indépendants, tous deux traités par `parsing/msvc_env.py` :

Un chemin figé vers un toolset MSVC casse à la première mise à jour de Visual
Studio. La détection passe par `vswhere.exe`, dont l'emplacement est stable, puis
lit le toolset par défaut dans `Microsoft.VCToolsVersion.default.txt`.

castxml lance `cl.exe` pour détecter les répertoires d'include, et `cl` a besoin
de `INCLUDE`, `LIB` et `PATH` positionnés. Hors d'une invite développeur, il
échoue avec un laconique `program not executable` même quand le chemin est
correct. `apply_vcvars()` charge l'environnement vcvars dans `os.environ` avant
tout appel.

Vérifier aussi la cohérence d'architecture : Python, le toolset MSVC
(`Hostx64/x64`) et l'application cible doivent être sur la même architecture.

---

## 6. Pièges pygccxml

Tous vérifiés sur du parsing réel, pas de mémoire. Plusieurs sont **silencieux**
et produisent des données fausses sans lever d'exception, ce qui en fait les
plus coûteux.

**`class_t` n'a pas de `decl_type`.** Seuls `variable_t` et `typedef_t` en ont.
Une struct imbriquée est listée parmi les membres au même titre qu'un champ.

**`variables()` est récursif par défaut.** Il remonte les membres des types
imbriqués mélangés à ceux du parent, sans marqueur de provenance. Toujours
`recursive=False`. Silencieux : on obtient une liste plausible mais fausse.

**`byte_offset` et `byte_size` sont des flottants.** Pour un champ de bits,
l'offset est fractionnaire : `392.125` signifie octet 392, bit 1. Un `int()`
naïf perd l'information de position binaire.

**`remove_alias()` reconstruit le type et perd `byte_size`.** Un `pointer_t` qui
annonçait 8 octets en annonce 0 après résolution. Lire la taille sur le type
d'origine, et ne se rabattre sur le type résolu qu'en secours. Silencieux.

**Une struct ou union anonyme a un `name` vide et un `decl_string` égal au nom
de la classe englobante.** Deux conséquences : le type affiché est faux si on se
fie à la chaîne, et un garde-fou anti-cycle basé sur `decl_string` coupe la
descente à tort. Passer par la déclaration et donner une clé d'identité
distincte aux types anonymes.

**Les membres statiques ont un `byte_offset` de 0.0** qui ne signifie rien.
Filtrer sur `type_qualifiers.has_static`.

**`classes(header_file=...)` est récursif** et remonte aussi les types imbriqués
et anonymes. Pour obtenir les racines, filtrer sur
`isinstance(cls.parent, namespace_t)`.

**Le filtre `header_file` compare des chaînes.** Sur Windows, casse et
séparateurs diffèrent, ce qui donne une liste vide sans erreur. Comparer des
`os.path.normcase(os.path.abspath(...))`.

**Un type incomplet**, pointé mais jamais défini, donne un `class_declaration_t`
sans `byte_size`.

**Les templates n'existent dans l'AST que s'ils sont instanciés.** Une
instanciation explicite dans le header d'essai les rend visibles.

**Les structures auto-référençantes bouclent** sans garde-fou.

**`cls.bases` ne donne ni l'offset des bases ni leur caractère virtuel.**
`is_virtual` vaut toujours `False`. castxml écrit pourtant ces informations dans
des éléments `<Base type=… virtual=… offset=…>`, que pygccxml ne lit pas.
`parsing/castxml_bases.py` enveloppe le scanner SAX de pygccxml pour les
recueillir. Silencieux : sans cela, les membres hérités seraient mal placés.

**Un `typedef` de scalaire n'a pas de nature connue.** `decl_string` d'un membre
`Vitesse v;` donne `::Vitesse`, pas `float`. Silencieux : l'IHM n'affichait rien,
et le `.rvndesc` en faisait un entier signé. `Field.type_name` garde l'alias,
pour l'affichage ; `Field.base_type` porte le type réel. Pour lire des octets,
passer par `Field.scalar_type`.

**Le type sous-jacent d'une enum n'est pas lu.** Il décide du signe : sur 3 bits,
5 se lit 5 ou -3. castxml ne l'écrit que dans son format récent
(`--castxml-output=1`), que `castxml_bases.simplify` ramène à ce que pygccxml sait
lire. `char8_t`, `char16_t` et `char32_t`, inconnus de pygccxml, y sont ajoutés.

**Un champ de bits sans nom (`int : 3;`) est une variable comme une autre.** C'est
du bourrage : il est écarté.

**`declarations.is_class()` répond vrai sur un pointeur vers une classe.**
Tester `is_pointer()` d'abord.

**Un destructeur virtuel n'est pas un `member_function_t`.** Chercher les
méthodes virtuelles parmi les seuls `member_function_t` rate les types dont
seul le destructeur est virtuel, cas courant. Tester `calldef_t`.

**`pygccxml` 2.x a renommé `variable_t.type` en `decl_type`.** Beaucoup
d'exemples en ligne utilisent encore l'ancienne API.

### Commentaires de documentation

Chaque `Struct` et chaque `Field` porte un `doc`, affiché par `scry dump`,
l'inspecteur, l'infobulle du tree-table, l'export JSON et, en infobulle
aussi, le visualiseur C++ natif.

castxml sait rapporter les commentaires, mais seulement les commentaires
Doxygen attachés par clang (`///`, `///<`, `/** */`), et un seul par
déclaration : un `///` placé avant un membre qui porte aussi un `///<` est
perdu. Les headers tiers documentent surtout avec de simples `//`. Scry relit
donc le source à la ligne que castxml donne pour chaque déclaration
(`parsing/comments.py`, sans pygccxml, testé sur des chaînes) :

- le bloc de commentaires collé au-dessus, sans ligne vide, en `//` ou
  `/* */` ;
- le commentaire de fin de ligne, même poursuivi sur plusieurs lignes.

Les deux sont concaténés. Un `//` dans une chaîne d'initialisation n'ouvre pas
de commentaire, et un `///<` seul sur sa ligne n'est pas attribué au membre
suivant. `[introspection] comments = false` désactive la lecture.

Ni Doxygen ni réécriture du header : la position donnée par castxml suffit.

### Piège castxml

castxml embarque un clang. Un castxml ancien face à des en-têtes MSVC récents
produit des erreurs de parsing dans `<type_traits>` ou `<xstring>`, avec des
messages qui ne ressemblent pas à un problème de configuration. Deux sorties :
mettre castxml à jour, ou épingler un toolset MSVC plus ancien via
`[castxml] toolset`.

`toolset` est cherché dans tous les Visual Studio installés : avec VS 2026 et
VS 2022 côte à côte, `14.44` désigne celui de VS 2022. Sans lui, c'est le plus récent
qui sert, même si le projet se compile avec l'autre.

**En C++20, mettre castxml à jour ne suffit pas.** castxml se présente à la STL comme
le vrai cl, et elle utilise alors des intrinsèques que clang n'a pas : tout header qui
inclut `<string>` échouait. Scry les remplace (`parsing/msvc_cxx20.h`). Reste un cas :
un header qui appelle `std::format` dans son propre code n'est pas lisible.

---

## 7. Ce que génère le template, et pourquoi

`scry gen` écrit trois headers dans `Generated/`.

**`abi_checks.generated.h` : des `static_assert` sur `sizeof`, `alignof`,
`offsetof`, et sur chaque membre.** Il n'a aucune dépendance et ne contient aucun code : il est fait
pour être inclus dans le build de l'application cible, dans chaque
configuration. Le modèle vient de castxml, le binaire vient du compilateur
cible ; si les deux divergent, la compilation casse au lieu de produire un
visualiseur qui lit à côté. Sans ces assertions, un visualiseur mémoire se
trompe silencieusement, et le diagnostic coûte des heures.

`offsetof` n'est fiable que sur les membres de premier niveau, non statiques et
hors champs de bits. Les assertions ne sont émises que pour ceux-là, s'ils sont
publics. Pour chacun : son offset, sa taille, le nombre et la taille de ses
dimensions, et son type. Un type fondamental est comparé par ce qui change la
lecture des octets (taille, entier ou flottant, signe, booléen), pas par son nom :
`int64_t` est un `long` sous Linux et un `long long` sous Windows. Une enum et un
pointeur sont reconnus comme tels ; d'une structure, seule la taille est vérifiée,
son contenu l'étant par ses propres assertions si elle fait partie du modèle.

Hors de portée : membres privés ou protégés, champs de bits (voir
`tests/test_ordre_bits.py`), intérieur des structures anonymes, membres statiques ;
d'une référence, seuls la nature et, hors MSVC, l'offset (cl ne sait pas le donner).

### Qui calcule le layout, et ce qui le fait varier

Les offsets ne viennent pas de `cl.exe` mais de clang, dans castxml : son
`MicrosoftRecordLayoutBuilder` réimplémente les règles MSVC, bizarreries
comprises, parce que clang-cl doit être compatible binaire avec MSVC. `cl`
n'intervient que pour fournir ses macros prédéfinies et ses chemins d'include.
Ce sont des constantes de compilation : le runtime n'apporterait rien de plus
juste.

Le layout dépend donc de ce que voit le préprocesseur, pas de l'optimisation :

| Facteur | Effet |
|---|---|
| `/O2`, `/Od`, `/GS`, `/RTC`, garde du tas debug | aucun sur `sizeof` et `offsetof` |
| `/MDd`, donc `_ITERATOR_DEBUG_LEVEL=2` | `vector` 24 → 32, `string` 32 → 40, `map` 16 → 24 |
| `#pragma pack` dans le header parsé | pris en compte, clang le lit |
| `/Zp`, `pack` non refermé par un header inclus avant | invisible pour castxml |
| macros du projet qui conditionnent des membres | à reporter dans `[castxml] defines` |
| architecture | `[castxml] arch` |

`[castxml] cl_flags` transmet à `cl` les options de la configuration visée,
`/MDd` par exemple, pour que castxml voie les mêmes macros. `scry verify`
compile ensuite `abi_checks.generated.h` avec le vrai `cl`, pour chaque profil
de `[verify] profiles`, et dit pour quelles configurations le modèle tient.

Hors Windows, avec `[castxml] compiler = gcc` ou `clang`, `scry verify` passe
par `g++` ou `clang++` en `-fsyntax-only` (`[verify] cxx` pour en forcer un),
avec les profils de `[verify] gnu_profiles`. Le pendant de `/MDd` y est
`-D_GLIBCXX_DEBUG`, qui grossit les conteneurs de libstdc++ exactement de la
même façon : le profil `debug` par défaut échoue tant que castxml n'a pas vu
la macro (`[castxml] extra_cflags`). C'est ce qui rend la vérification d'ABI
possible en CI Linux, avec `pip install castxml`.

**Structures `packed` sous gcc.** gcc et clang ne sont pas toujours d'accord sur
`__attribute__((packed))` quand un membre n'est pas un type simple (il a des
membres privés, une base, une méthode virtuelle) : gcc 12 peut garder son
alignement là où clang le serre. Scry donne la réponse de clang. `scry verify`
le voit quand `sizeof`, `alignof` ou l'offset d'un membre direct change.

**Structures au hasard.** `tests/structures_alea.py` tire des types C++ au sort
(bits, unions, bases, tableaux, alias, packing) et compare Scry au compilateur,
bit par bit et valeur par valeur. La suite en rejoue trois lots. Pour chercher
du neuf, avant une livraison ou après un changement de compilateur :

```bash
python tests/structures_alea.py --lots 200 --graine 5000
python tests/structures_alea.py --lots 200 --wsl Debian   # l'ABI de Linux, depuis Windows
```

| Profil gnu par défaut | Options | Effet sur le layout |
|---|---|---|
| `release` | `-O2` | aucun |
| `debug` | `-D_GLIBCXX_DEBUG` | `vector`, `string`, `map`, `optional`… grossissent |

**`read.generated.h` : les fonctions de lecture par offset.** `read_at`, `read_bits` et
leurs voisines, sans ImGui ni header source. Ce sont elles que nomme la ligne « Lecture
C++ » de l'inspecteur : inclure ce seul fichier suffit pour s'en servir, dans l'espace
de noms de `[codegen] namespace`.

```cpp
#include "read.generated.h"
float altitude = scry::read_at<float>(base, 12);     // base : const uint8_t*
```

Avec le header d'origine, copier toute la structure est plus simple :
`std::memcpy(&t, buffer, sizeof t)`, si elle est trivialement copiable. Inclure
`abi_checks.generated.h` vérifie que sa disposition est la bonne.

**`introspection.generated.h` : le rendu ImGui.** Il inclut les deux autres.

**Des fonctions de rendu qui lisent par offset depuis un `const uint8_t*`.**
Elles ne nomment jamais le type réel, donc elles fonctionnent indifféremment sur
une instance locale, un bloc de mémoire partagée ou un buffer réseau. Chaque
niveau d'imbrication introduit une base locale et des offsets relatifs.

La lecture passe par `memcpy` dans une variable locale plutôt que par un
`reinterpret_cast` déréférencé : un bloc reçu d'une SHM n'offre aucune garantie
d'alignement, et le cast direct est un comportement indéfini sur les
architectures qui l'exigent.

---

## 7 bis. Diff d'ABI entre deux livraisons d'un header

Une bibliothèque précompilée livre une nouvelle version de son header : si un
layout a changé, tout lecteur par offset lit à côté, et aucun compilateur ne
le signale. On garde l'export d'une version de référence et on compare :

```
scry json ref.json            une fois, sur la livraison de référence
scry diff ref.json            à chaque livraison : parse les headers courants
scry diff ref.json new.json   ou compare deux exports
```

L'export porte la plateforme qui l'a produit (compilateur, toolset,
architecture, standard, `cl_flags`, macros) : `scry diff` prévient quand les
deux modèles ne viennent pas de la même cible, les écarts pouvant alors venir
d'elle et non du header. L'ancien format, une simple liste de structures, est
encore lu.

Code de retour 1 quand un changement fait lire à côté un lecteur de
l'ancienne version : structure ou membre supprimé, `sizeof`, `alignof`,
offset, taille, type ou bits d'un membre modifiés. Un simple ajout, structure
nouvelle ou membre logé dans un trou de padding, est affiché sans échec, sauf
avec `--strict`. Les membres sont appariés par chemin d'accès (`obj.a.b`).

Code de retour 1 aussi quand un header n'a pas pu être lu : la comparaison est
alors annoncée incomplète. `dump`, `gen`, `json`, `raven` et `verify` rendent
de même 1 si un header est en échec, même si les autres sont exportés.

---

## 7 ter. Lecture live en mémoire partagée

```
scry producer --run                        terminal 1 : publie
scry watch                                 terminal 2 : affiche en continu
scry ui          puis « mémoire partagée »  ou l'IHM Python
scry viewer --run   puis « mémoire partagée »  ou le visualiseur natif (--shm)
```

**Le protocole** est dans `src/scry/runtime/scry_shm.h`, header C++17
autonome, Windows et POSIX, copié dans `Generated/` à côté des headers
générés. Un segment nommé contient un en-tête de 128 octets (magic `SCRY`,
version, taille de la charge, compteur de séquence, horodatage, nom du type)
suivi des octets bruts d'une instance. Le nom du type publié permet au lecteur
de choisir la bonne structure, et sa taille de refuser un layout différent.

**Seqlock.** L'écrivain rend la séquence impaire, copie, la rend paire. Le
lecteur lit la séquence, copie, relit : impaire ou changée, la copie est
déchirée et il recommence. Aucun verrou, l'écrivain n'attend jamais. Vérifié
sous charge : producteur publiant sans pause, 300 lectures Python, aucune
copie déchirée (`tests/test_shm.py`) ; même essai du chemin Win32, compilé
avec mingw et exécuté sous wine.

**Ordre mémoire : lecteur Python sur x86 et x64 seulement.** Le lecteur Python
n'a aucune barrière : il compte sur l'ordre fort des processeurs x86 et x64.
Sur ARM, une copie déchirée pourrait passer pour cohérente ; il le signale par
un `RuntimeWarning` à l'ouverture. Le lecteur C++ (`scry::shm::Reader`, donc
`scry viewer`) a ses barrières et convient partout. Des deux côtés, la copie de
la charge est un `memcpy` non atomique : course de données au sens strict du
standard C++, mais schéma seqlock courant.

**Le producteur de démonstration** (`scry producer`) est généré depuis le
modèle et inclut le header ABI : s'il compile, la charge a le layout annoncé.
Il publie le motif de démo décalé à chaque tick, `(i * 7 + 3 + tick) % 251` :
au tick 0, ce sont les octets du « motif de démo » des deux IHM. Une vraie
application publie ses objets en deux lignes :

```cpp
#include "scry_shm.h"
scry::shm::Publisher pub("scry_moteur", sizeof(Etat), "moteur::Etat");
pub.publish(etat);   // à chaque mise à jour
```

**Lecteurs.** `scry.runtime.shm.ShmChannelSource` est une `MemorySource` :
`refresh()` prend un instantané cohérent, `read()` lit toujours dans le
dernier, pour que tous les membres affichés viennent de la même publication.
Sous POSIX il ouvre le segment en lecture seule par `shm_open` et `mmap`, sans
`multiprocessing.shared_memory` : avant Python 3.13, son `resource_tracker`
détruit à la sortie du lecteur tout segment ouvert, sous les pieds du
producteur. Le visualiseur natif utilise `scry::shm::Reader`, et retente la
connexion deux fois par seconde si le producteur démarre après lui.

Si le producteur redémarre avec une autre structure pendant qu'un lecteur est
ouvert, `snapshot()` (C++) et `refresh()` (Python) ne rendent plus rien et
`stale` devient vrai : il faut rouvrir le canal. Les deux IHM le font seules,
`scry watch` s'arrête avec un message.

Rappel : les octets publiés sont ceux de l'objet, pointeurs et vtable
compris. Ils n'ont de sens que dans le processus producteur ; la lecture par
offset reste valide, pas le déréférencement.

---

## 8. Python embarqué : bindings pybind11 générés

Cas visé : une application C++ (un système observé par exemple) embarque un
interpréteur Python, et des scripts lisent et modifient ses interfaces **dans
son propre cycle**, sans IPC ni copie. Tout le code de liaison est généré par
Scry depuis les headers, sans les modifier :

```
scry gen --pybind -H app/interfaces.h
```

| Fichier généré | Rôle |
|---|---|
| `scry_pybind.generated.h` | `register_types` (types et méthodes), `register_functions` (fonctions libres), `register_globals` (variables globales), `register_all` |
| `scry_module.generated.cpp` | le module embarqué complet : `PYBIND11_EMBEDDED_MODULE(sut, m) { register_all(m); }` |
| `sut.pyi` | stub pour l'autocomplétion, variables et fonctions comprises |
| `scry_pybind.cmake` | `scry_pybind_embed(mon_app)` : includes, module, `pybind11::embed` |

Côté application, il ne reste qu'à démarrer l'interpréteur et appeler un
script à chaque cycle (voir [autotest/](autotest/README.md) pour un hôte
complet, `autotest_embed.h`) :

```cpp
extern Etat g_etat;               // dans interfaces.h, défini par l'appli
py::scoped_interpreter python;    // une fois
py::object step = py::module_::import("script").attr("step");
for (;;) { cycle(); step(); }
```

```python
import sut
etat = sut.app.g_etat          # vue typée sur app::g_etat : aucune copie
def step():
    etat.moteur.regime += 10   # écrit dans la mémoire C++
    sut.app.g_temps            # scalaire global : relu à chaque accès
    etat.moteur.couper()       # méthode du header, appelée en place
    sut.app.regler(sut.app.Mode.Vol)   # fonction libre du header
```

### Appeler les fonctions du header

Les fonctions libres des headers et les méthodes publiques non virtuelles sont
exposées elles aussi : un script ne se contente pas de reposer des variables,
il pilote. Les arguments sont nommés (`m.pousser(delta=1.5)`), les valeurs par
défaut reprises quand elles se réécrivent sans risque, les surcharges levées
par leur signature exacte, et une méthode qui rend une référence rend une
**vue**, pas une copie :

```python
moteur = sut.app.moteur_courant()   # app::Moteur& : vue sur l'objet du C++
moteur.regime = 99.0                # écrit dans le système observé
assert sut.app.g_moteur.regime == 99.0
```

Une seule règle à retenir sur ce qui est lié : **il faut que la définition soit
dans le header**. Une fonction seulement déclarée, `double compute_trim(const
Etat&);`, a son symbole dans la bibliothèque du tiers ; la citer ferait échouer
l'édition de liens du module entier. Elle est donc écartée, et le header généré
dit pourquoi, en clair, à la ligne où elle aurait dû être. Pour l'exposer quand
même, il faut la **nommer sans joker** dans `[pybind] functions` : c'est ainsi
qu'on déclare assumer l'édition de liens.

```ini
[pybind]
functions = app::*; app::compute_trim   ; le motif large ne suffit pas pour la seconde
hide_functions = *::detail::*
```

Sont également écartées, chacune avec sa raison dans le code généré : les
fonctions variadiques, les méthodes virtuelles — les appeler marcherait, les
redéfinir depuis Python demanderait une classe relais, et promettre à moitié
vaut moins que refuser clairement —, les méthodes non publiques, et tout ce qui
prend ou rend un type que le module n'expose pas. `scry dump` liste l'API telle
qu'elle est, `declaree seulement` compris.

### Conteneurs : `std::vector` et paires pointeur + compteur

Les interfaces réelles en sont pleines. En Python embarqué, même processus,
`data()` et `size()` sont parfaitement lisibles :

| Membre C++ | En Python |
|---|---|
| `std::vector<double>` | vue numpy sans copie ; `v = [1.0, 2.0]` réaffecte, la taille suit |
| `std::vector<Point>` | `VectorView`, éléments par référence |
| `std::vector<std::string>`, `std::vector<Mode>` | `VectorView`, éléments par copie |
| `std::string` | `str`, par copie |
| `Point* wps` + `int nb_wps` | `ArrayView`, déclaré dans `[pybind] spans` |

```ini
[pybind]
spans = app::Plan::wps: nb_wps
```

Rien ne permet de deviner qu'un pointeur et un entier voisins vont ensemble, ni
lequel borne l'autre : c'est une déclaration, pas une heuristique. Une
déclaration qui ne désigne rien donne un commentaire dans le header généré, pas
un C++ qui ne compile pas — une faute de frappe dans `scry.ini` ne casse jamais
le build de l'application.

**Les deux sortes de vues ne se valent pas**, et c'est la chose à retenir :

- `VectorView` garde le **conteneur**, pas ses octets. Elle redemande `data()`
  et `size()` à chaque indexation, donc un `push_back` du côté C++ entre deux
  lignes de script ne laisse pas une vue pendante.
- une vue **numpy**, et `ArrayView` sur un span, tiennent une adresse. Elles
  sont refaites à chaque accès à l'attribut, ce qui suffit à l'usage normal
  (`plan.gains[2] = 1.0`), mais il ne faut **pas** les garder au-delà d'une
  modification du C++ : `g = plan.gains` puis un `resize()` côté système observé, et
  `g` pointe dans le vide.

### Interdire l'écriture là où elle n'a rien à faire

Par défaut, un script peut écrire n'importe quelle variable exposée, sorties du
modèle de vol comprises, qu'il ne devrait qu'observer. Deux garde-fous :

```ini
[pybind]
writable = app::inputs::*; app::Etat::consigne   ; tout le reste sans setter
read_only = false                                 ; ou bien : rien du tout
```

```bash
scry gen --pybind --read-only
```

La fermeture est réelle, pas cosmétique : plus de setter sur la propriété, et
la **vue numpy d'un tableau est elle-même marquée non inscriptible** — sans
quoi un script écrirait à travers elle malgré l'absence de setter, et la liste
blanche ne vaudrait rien. En lecture seule complète, les vues de tableaux et de
vecteurs perdent aussi `__setitem__`, car remplacer un élément entier est une
écriture comme une autre.

**Une limite à connaître : la granularité est le type et son membre, jamais un
chemin.** Il n'y a qu'une classe Python par type C++, donc si `a` et `b` sont
du même type, on ne peut pas rendre `a.x` inscriptible et `b.x` en lecture
seule. En pratique on nomme des namespaces d'entrées (`app::inputs::*`) ou des
membres précis d'un type (`app::Etat::consigne`), et cela suffit.

Deux cas restent écartés, dits en commentaire : `std::vector<bool>`, qui est une
spécialisation à champs de bits sans `data()`, et un `std::vector` **const**
d'agrégats — il n'y a qu'une classe de vue par type d'élément, et la rendre
laisserait écrire dedans. Un `std::vector` const numérique, lui, reste lisible :
sa vue numpy n'est pas inscriptible. Ni `append` ni `resize` depuis Python : la
taille d'un vecteur de structures ne change que du côté C++.

**Ce que Python voit.** Une variable globale devient une propriété du module
de son namespace (`app::g_etat` → `sut.app.g_etat`). Une structure est une vue
par référence, un scalaire ou une enum se lit et s'écrit en place. Un tableau
numérique est une vue numpy sans copie, un tableau de structures une séquence
d'éléments par référence, un `char[N]` une `str` dont la longueur est vérifiée.
Un pointeur vers une structure décrite donne une vue typée sur l'objet pointé,
ou `None`. Une variable `const` est en lecture seule. Écrire un nom inconnu
lève `AttributeError` : une faute de frappe ne crée pas un attribut qui
n'écrit nulle part. Les variables `static` d'un header ne sont jamais
exposées, car chaque unité de compilation en a sa propre copie.
`[pybind] expose` et `hide` filtrent par motif sur le nom qualifié.

Les membres hérités s'atteignent depuis la classe dérivée, comme en C++. Les
membres non publics ne sont jamais nommés par les bindings, car le code ne
compilerait pas : ils restent lisibles par offset (`scry watch`, IHM). Les
commentaires du header deviennent des docstrings : `help(sut.app.g_sensor)`
les affiche. Un type à destructeur privé (singleton) est exposé en vue, sans
constructeur Python.

**Coût, mesuré** (g++ -O2, Python 3.11, un cœur de serveur ; ordres de
grandeur) :

| Accès | Coût |
|---|---|
| élément d'une vue numpy (`v[1] = 2.0`) | ~60 ns |
| lecture d'une globale scalaire (`sut.app.g_temps`) | ~110 ns |
| membre d'une vue gardée (`etat.mode = 1`) | ~220 ns |
| chemin complet (`sut.app.g_etat.mode = 1`) | ~360 ns |
| écriture d'une globale scalaire | ~420 ns |
| un cycle type : 5 lectures, 5 écritures, un pointeur suivi | ~4 µs |

Dans une boucle de 20 ms, c'est négligeable. Pour les scripts chauds, garder
les vues dans des variables (`etat = sut.app.g_etat`) plutôt que de refaire
le chemin à chaque cycle.

**Garde-fous.** Le header généré inclut les `static_assert` d'ABI : il ne
compile que si le layout du modèle est celui du compilateur. Le modèle porte
aussi les types qualifiés, les vraies valeurs des enums et une empreinte de
layout (`layout_hash`, FNV-1a 64 bits), identique en C++, en Python et dans le
JSON.

**Tests.** `tests/test_pybind_embed.py` compile un hôte C++ qui embarque
Python et le module généré (`tests/cpp/pybind_host.cpp`). Il exécute des
scripts, puis relit les octets des structures C++ aux offsets du modèle. Il
saute sans castxml, g++ ou libpython.

**Autotest.** Le dossier [autotest/](autotest/README.md) bâtit là-dessus un
runtime de scénarios (`async def`, `await cycles(n)`, `expect(...)`) piloté
par le séquenceur de l'application. `autotest/run_demo.sh` (Linux) ou
`autotest\run_demo.bat` (Windows) construit et lance la démo avec CMake.

En mise au point, le mode **veille** (`cfg.watch = true`, ou `--watch` sur la
démo) évite de relancer le système observé : l'autotest surveille la date des
fichiers de scénarios et rejoue une passe dès qu'un seul change. Le système observé
garde son état, puisque c'est lui qui continue de tourner.

---

## 9. Plan de développement : état final (30 décembre 2026)

Scry a un but : donner l'introspection de vieux headers C++, et faire comprendre
leur place en mémoire. Ses IHM en sont la preuve et l'exemple ; observer, forcer,
enregistrer et tracer sont le métier de Vigie. Le plan est clos sur cette base.
Les repères (A1, B1…) sont ceux du plan d'origine, retiré du dépôt et toujours
lisible : `git show 7053655^:docs/AMELIORATIONS.md`.

**Fait**

| Repère | Sujet |
|---|---|
| A1, A2, A3 | CI Linux et Windows, vérification sous MSVC, ordre des champs de bits |
| B1, B2, B3 | Python embarqué : fonctions du header, vues sur les conteneurs, rechargement à chaud |
| B5, B6 | Python embarqué : budget de temps par cycle, liste blanche d'écriture |
| B8, en partie | unités lues dans les commentaires (IHM, `.rvndesc`) ; pas les bornes |
| C1 | filtrage des types |
| D2, en partie | `scry raven --endian big` ; le décodage Python reste petit-boutiste |
| D5 | descripteur `.rvndesc` pour Vigie (`scry raven`) |
| E1, F1 | cache de parsing par défaut, nettoyage |
| hors plan | IHM Python sur imgui-bundle, identité visuelle, valeurs et éléments des tableaux dans les deux IHM, `scry audit` |

**Passé à Vigie** : enregistrement et rejeu (B7), transport réseau (C5).

**Abandonné**, parce que Vigie le fait ou que c'est son rôle : édition des valeurs
(C2), courbes (C3), alertes sur condition (C4).

**Pas fait, à reprendre seulement si un besoin réel se présente** : conteneurs STL
illisibles à distance (A4), bases virtuelles (A5), vue numpy d'une structure
entière (B4), couverture des scénarios (B9), conseiller de layout (C6),
instanciation de templates par la configuration (D1), renommages dans `scry diff`
(D3), schéma JSON publié (D4), bindings en plusieurs fichiers (E2), wheel publiée
(E3), module CMake (E4), découpage des gros modules (F2).

### Qui prouve quoi

| Preuve | Ce qu'elle établit |
|---|---|
| `static_assert` générés | `sizeof` et `alignof` des structures ; offset, taille, dimensions et type des membres publics de premier niveau : ceux du vrai compilateur |
| visualiseur C++ (`scry viewer`) | ces assertions compilent, et le C++ généré relit les octets ; il ne lit **pas** le `.rvndesc` |
| `tests/test_valeurs_cpp.py` | le C++ généré retrouve les valeurs écrites par le compilateur, et les mêmes que l'IHM Python |
| `tests/test_ordre_bits.py`, `tests/test_raven_e2e.py` | le `.rvndesc` décrit les bons bits ; Vigie le relit de bout en bout |

`tests/test_asserts_membres.py` abîme le modèle, un membre à la fois, et vérifie que
le compilateur refuse chaque description fausse.

---

## 10. Notes pour un agent reprenant le projet

- Toute modification liée au parsing va dans `parsing/introspect.py`. Si un
  autre module a besoin d'importer pygccxml, enrichir le modèle plutôt que
  contourner.
- Ne pas coder de chemin en dur. Tout passe par `config.py` et `scry.ini`.
- Les ressources embarquées se résolvent via `importlib.resources`, jamais par
  rapport au répertoire courant.
- Vérifier les hypothèses sur l'API pygccxml en parsant réellement un header
  d'essai. Plusieurs comportements sont contre-intuitifs et la documentation
  n'est pas exhaustive.
- Après toute modification du template, compiler réellement le C++ généré. Un
  header d'essai plus un stub ImGui minimal suffisent, et les `static_assert`
  valident au passage la cohérence du modèle avec le compilateur.
- Les offsets relatif et absolu ne sont pas interchangeables. Le template
  utilise le relatif avec des bases locales, l'UI et le lecteur mémoire
  utilisent l'absolu. Les confondre produit un affichage correct sur le premier
  élément d'un tableau et faux sur les suivants, ce qui est difficile à repérer.
