"""Extraction du modele a partir de headers C++, via pygccxml et castxml.

Tout le savoir sur les pieges de pygccxml est concentre ici. Le reste du projet
ne voit que scry.model.

MULTI-FICHIERS
--------------
Chaque header est parse SEPAREMENT, et la fusion se fait sur le modele, pas sur
les arbres de declarations. Ce n'est pas un choix de confort.

parser.parse() passe par project_reader_t, qui execute systematiquement
_join_class_hierarchy(), une phase destinee a reconcilier les arbres issus de
plusieurs fichiers. Elle plante sur les hierarchies de templates de la STL :

    leaved_base = leaved_classes[self._create_key(base_info.related_class)]
    KeyError: (('...type_traits', 1874), ('::', 'std', 'type'))

La classe de base existe dans l'AST mais pas dans la liste aplatie construite
par la fusion. C'est reproductible des qu'un header inclut <variant>,
<optional>, <string> ou <map>, donc en pratique des qu'on sort du C
structurel. On refait ici le pipeline utile a la main, et la fusion se passe
plus haut, sur des dataclasses plates ou elle est triviale et verifiable.

Bonus : la fusion au niveau du modele detecte qu'un meme type a deux layouts
differents selon le header d'ou on l'observe. C'est un signal d'ABI, pas un
detail d'implementation.

A ne pas confondre avec les repertoires d'include, qui restent de simples -I
passes a castxml via [castxml] include_paths.

PIEGES PYGCCXML, chacun rencontre pour de vrai
----------------------------------------------
  * class_t n'a pas de decl_type. Seuls variable_t et typedef_t en ont. Une
    struct imbriquee apparait dans la liste des membres au meme titre qu'un
    champ, d'ou l'AttributeError classique.
  * variables() est RECURSIF par defaut et remonte les membres des types
    imbriques melanges a ceux du parent. Il faut recursive=False.
  * byte_offset et byte_size sont des flottants. Pour un champ de bits,
    l'offset est fractionnaire : 392.125 signifie octet 392, bit 1.
  * remove_alias() reconstruit le type et perd byte_size. Un pointer_t qui
    annoncait 8 octets en annonce 0 apres resolution.
  * Les membres statiques ont un byte_offset de 0.0 qui ne veut rien dire.
  * Une struct ou union anonyme a un name vide, et son decl_string vaut le nom
    de la classe englobante, ce qui est trompeur.
  * classes() est recursif et remonte aussi les types imbriques et anonymes.
    Pour une liste de racines, filtrer sur parent == namespace.
  * Le filtre par fichier compare des chaines. Sur Windows, casse et
    separateurs different, d'ou des listes vides sans erreur.
  * remove_cv() perd une dimension d'un tableau const ou volatile qui en a
    plusieurs : const char [3][4] devient char [3]. Passer par _remove_cv.
  * Un type incomplet, pointe mais jamais defini, donne un class_declaration_t
    sans byte_size.
  * Les templates n'existent dans l'AST que s'ils sont instancies.
  * Les structures auto-referencantes bouclent sans garde-fou.
  * declarations.is_class() repond vrai sur un pointeur vers une classe.
    Tester is_pointer() avant, comme le fait _describe_type.
  * cls.bases ne donne ni l'offset des bases, ni leur caractere virtuel :
    is_virtual vaut toujours False. castxml les ecrit pourtant, dans des
    elements <Base> que pygccxml ne lit pas. Voir castxml_bases.
"""

import copy
import fnmatch
import glob
import hashlib
import logging
import os
import struct as _struct
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from pygccxml import declarations, parser, utils
from pygccxml.parser import declarations_joiner, source_reader

from scry import model
from scry.config import Config, load_config
from scry.parsing import castxml_bases
from scry.parsing.comments import SourceComments

# pygccxml ignore les elements <Base> de castxml, donc l'offset des classes de
# base : on les recueille au passage (voir castxml_bases).
castxml_bases.install()


CACHE_FORMAT = "epic-1"


def _file_stamp(path: str) -> str:
    """Taille et date d'un fichier, "" s'il n'existe pas : assez pour voir changer
    un executable, sans le relire a chaque parsing."""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    return "%s:%d:%d" % (path, st.st_size, st.st_mtime_ns)


class _CountingCache(parser.file_cache_t):
    """Cache pygccxml qui compte ses mises a jour : une mise a jour, c'est castxml qui
    a tourne. Sert aux temps affiches en -v (piste E1)."""

    def __init__(self, path: str):
        # « Loading cache file » a chaque commande, maintenant que le cache est actif
        # par defaut : du bruit. Le fichier et l'origine de chaque header sont en -v.
        utils.loggers.declarations_cache.setLevel(logging.WARNING)
        super().__init__(path)
        self.scry_path = path
        self.updates = 0

    @staticmethod
    def _with_path(source_file, configuration):
        """Configuration dont la signature porte aussi le chemin du header.

        pygccxml reconnait un header a son contenu seul. Le meme header lu a un autre
        chemin recevait les declarations du premier, situees dans l'autre fichier : aucune
        n'etait retenue, et la lecture rendait 0 structure sans erreur. Un #include relatif
        peut aussi y designer un autre fichier. La copie ne sert qu'a la cle du cache.
        """
        signed = copy.copy(configuration)
        signed.working_directory = "%s|%s" % (configuration.working_directory, _norm(source_file))
        return signed

    def cached_value(self, source_file, configuration):
        return super().cached_value(source_file, self._with_path(source_file, configuration))

    def update(self, source_file, configuration, declarations, included_files):
        self.updates += 1
        return super().update(source_file, self._with_path(source_file, configuration),
                              declarations, included_files)


def cache_files(cfg: Config) -> List[str]:
    """Les fichiers du cache de parsing de cette configuration, une variante par
    compilateur et options (« parse_cache.<cle>.dat »). [] si le cache est coupe."""
    cache_file = cfg.cache_file
    if not cache_file:
        return []
    base, ext = os.path.splitext(str(cache_file))
    return sorted(glob.glob(glob.escape(base) + ".*" + ext))


class IntrospectionError(RuntimeError):
    pass


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _int_or_none(value) -> Optional[int]:
    """byte_size et byte_offset sont des flottants chez pygccxml."""
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _remove_cv(t):
    """declarations.remove_cv, juste aussi sur un tableau a plusieurs dimensions.

    'const char noms[3][4]' est un tableau de tableaux de const char. pygccxml suppose le
    const juste sous le premier tableau et saute un etage : il rendait un char [3].
    """
    if not declarations.is_const(t) and not declarations.is_volatile(t):
        return t
    nu = declarations.remove_alias(t)
    if isinstance(nu, declarations.array_t):
        return declarations.array_t(_remove_cv(nu.base), nu.size)
    return declarations.remove_cv(t)


def _qualified_name(decl) -> str:
    """Nom qualifie sans le :: initial.

    Indispensable en multi-fichiers : deux namespaces peuvent contenir un type
    du meme nom court. C'est aussi ce qu'il faut au C++ genere pour ecrire
    sizeof() et offsetof() correctement.
    """
    try:
        full = declarations.full_name(decl)
    except Exception:
        return decl.name
    return full[2:] if full.startswith("::") else full


class ParseReport(object):
    """Ce qui s'est passe pendant un parsing multi-fichiers.

    Separe du resultat : le modele reste une simple liste de Struct, et les
    incidents sont consultables sans polluer les consommateurs qui s'en fichent.
    """

    def __init__(self):
        self.parsed = []        # type: List[str]
        self.failures = []      # type: List[Tuple[str, str]]
        self.duplicates = []    # type: List[str]
        self.conflicts = []     # type: List[str]
        self.filtered = []      # type: List[str]   types ecartes par le filtre
        # Fonctions vues mais non retenues : (signature, raison). Sans cette
        # trace, une fonction absente du module resterait inexplicable.
        self.skipped_functions = []   # type: List[Tuple[str, str]]
        # Membres de taille variable ('Message : charge') : la charge suit la structure,
        # sizeof ne la compte pas, et ni l'IHM ni le .rvndesc ne la decrivent.
        self.variable_size = []  # type: List[str]
        # Piste E1 : (header, secondes, "cache" ou "castxml"), et le fichier de cache.
        self.timings = []       # type: List[Tuple[str, float, str]]
        self.cache_path = None  # type: Optional[str]

    @property
    def ok(self) -> bool:
        return not self.failures and not self.conflicts

    def lines(self, verbose: bool = False) -> List[str]:
        """Incidents a afficher. Les doublons sont du bruit courant des qu'un
        header commun est inclus partout : ils ne sortent qu'en verbeux."""
        out = []
        for path, err in self.failures:
            out.append("[echec] %s : %s" % (os.path.basename(path), err))
        for msg in self.conflicts:
            out.append("[conflit] %s" % msg)
        for msg in self.variable_size:
            out.append("[taille variable] %s : la charge suit la structure, sizeof ne la "
                       "compte pas et elle n'est pas decrite" % msg)
        if verbose:
            for msg in self.duplicates:
                out.append("[doublon] %s" % msg)
            if self.filtered:
                noms = ", ".join(self.filtered[:8])
                if len(self.filtered) > 8:
                    noms += ", ..."
                out.append("[filtre] %d type(s) ecarte(s) : %s" % (len(self.filtered), noms))
            for signature, raison in self.skipped_functions:
                out.append("[fonction] %s : %s" % (signature, raison))
            out.append("[cache] %s" % (self.cache_path or "coupe ([paths] cache = off)"))
            for path, seconds, origin in self.timings:
                out.append("[temps] %s : %.2f s (%s)" % (os.path.basename(path), seconds, origin))
        return out


class Introspector(object):
    def __init__(self, cfg: Optional[Config] = None, include_types=None, exclude_types=None):
        """include_types et exclude_types priment sur [introspection] : ce sont
        les options -t et -x de la ligne de commande."""
        self.cfg = cfg or load_config()
        self._include_types = include_types
        self._exclude_types = exclude_types
        self._xml_config = None
        self.report = ParseReport()
        self._comments = SourceComments()
        self.variables = []  # type: List[model.Variable]
        self._variables_of = {}  # type: Dict[str, List[model.Variable]]
        self.functions = []  # type: List[model.Function]
        self._functions_of = {}  # type: Dict[str, List[model.Function]]
        # Taille d'un pointeur sur la cible : pygccxml ne la donne pas pour
        # l'element d'un tableau ('int* p[2]' restait sans taille). Relevee sur
        # le premier pointeur qui la porte ; d'ici la, celle de la cible
        # configuree (x86 : 4), a defaut celle de l'hote, que castxml imite.
        self._pointer_size = 4 if self.cfg.arch == "x86" else _struct.calcsize("P")

    # -- configuration ------------------------------------------------------
    def xml_config(self):
        if self._xml_config is not None:
            return self._xml_config

        cflags = ["-std=%s" % self.cfg.std]
        if self.cfg.extra_cflags:
            cflags.append(self.cfg.extra_cflags)

        common = dict(
            xml_generator="castxml",
            include_paths=list(self.cfg.include_paths),
            define_symbols=list(self.cfg.defines),
            cflags=" ".join(cflags),
            castxml_epic_version=1,     # voir castxml_bases : le type sous-jacent des enums
        )

        if self.cfg.compiler == "msvc":
            from scry.parsing.msvc_env import build_castxml_config
            self._xml_config = build_castxml_config(self.cfg, **common)
        else:
            path = str(self.cfg.castxml_path) if self.cfg.castxml_path else None
            if path is None:
                path, _ = utils.find_xml_generator()
            self._xml_config = parser.xml_generator_configuration_t(
                xml_generator_path=path,
                compiler=self.cfg.compiler,
                **common
            )
        return self._xml_config

    @property
    def read_comments(self) -> bool:
        return self.cfg.get_bool("introspection", "comments", True)

    def _doc(self, decl) -> str:
        return self._comments.for_decl(decl) if self.read_comments else ""

    @property
    def stop_on_error(self) -> bool:
        return self.cfg.get_bool("introspection", "stop_on_error", False)

    @property
    def include_types(self) -> List[str]:
        """Motifs des types a garder. Vide = tous."""
        if self._include_types is not None:
            return [str(p) for p in self._include_types]
        return self.cfg.get_list("introspection", "include_types")

    @property
    def exclude_types(self) -> List[str]:
        """Motifs des types a ecarter. L'emporte sur include_types."""
        if self._exclude_types is not None:
            return [str(p) for p in self._exclude_types]
        return self.cfg.get_list("introspection", "exclude_types")

    @property
    def root_globs(self) -> List[str]:
        """Motifs de fichiers dont les types sont retenus comme racines.

        Par defaut, seuls les headers explicitement parses fournissent des
        racines. Ces motifs permettent d'elargir aux headers atteints via les
        repertoires d'include, sans pour autant remonter toute la STL.
        """
        return self.cfg.get_list("introspection", "root_globs")

    # -- resolution des chemins ---------------------------------------------
    def resolve_headers(self, headers=None) -> List[str]:
        """Liste de headers absolus, dedupliquee, ordre stable.

        Accepte une chaine, une liste, ou rien. Sans argument, prend
        [paths] headers puis, a defaut, [paths] header. Les motifs glob sont
        developpes, y compris ** en recursif.
        """
        if headers is None:
            raw = self.cfg.get_list("paths", "headers")
            if not raw and self.cfg.header:
                raw = [str(self.cfg.header)]
        elif isinstance(headers, str):
            raw = [headers]
        else:
            raw = [str(h) for h in headers]

        if not raw:
            raise IntrospectionError(
                "Aucun header. Renseigne [paths] headers dans scry.ini, "
                "ou passe -H."
            )

        resolved = []
        seen = set()
        for entry in raw:
            for path in self._expand(entry):
                key = _norm(path)
                if key not in seen:
                    seen.add(key)
                    resolved.append(path)

        if not resolved:
            raise IntrospectionError(
                "Aucun fichier ne correspond a : %s" % ", ".join(raw))
        return resolved

    def _expand(self, entry: str) -> List[str]:
        path = entry if os.path.isabs(entry) else os.path.join(str(self.cfg.root), entry)
        if any(ch in entry for ch in "*?["):
            matches = sorted(glob.glob(path, recursive=True))
            if not matches:
                self.report.failures.append((entry, "aucune correspondance"))
            return [os.path.abspath(m) for m in matches if os.path.isfile(m)]
        full = os.path.abspath(path)
        if not os.path.isfile(full):
            raise IntrospectionError("Header introuvable : %s" % full)
        return [full]

    # -- parsing ------------------------------------------------------------
    def parse(self, headers=None) -> List[model.Struct]:
        """Parse un ou plusieurs headers et retourne le modele fusionne.

        Les variables globales des memes headers sont dans self.variables, et
        leurs fonctions dans self.functions.
        """
        self.report = ParseReport()
        self.variables = []  # type: List[model.Variable]
        self.functions = []  # type: List[model.Function]
        seen_variables = set()
        seen_functions = set()
        files = self.resolve_headers(headers)

        cache = self._open_cache()
        merged = {}          # nom qualifie -> Struct
        order = []           # noms, pour un ordre de sortie stable

        self.report.cache_path = getattr(cache, "scry_path", None)
        for full in files:
            start = time.perf_counter()
            updates = cache.updates if cache is not None else 0
            try:
                structs = self.parse_one(full, cache)
                # Une mise a jour du cache : castxml a tourne ; sinon, le cache a servi.
                origin = "cache" if cache is not None and cache.updates == updates else "castxml"
                self.report.timings.append((full, time.perf_counter() - start, origin))
            except Exception as exc:
                if self.stop_on_error:
                    raise
                self.report.failures.append((full, self._describe_failure(exc)))
                continue

            self.report.parsed.append(full)
            for struct in structs:
                self._merge(merged, order, struct, full)
            # Une variable vue depuis deux headers est la meme : la premiere suffit.
            for var in self._variables_of.pop(full, []):
                if var.qualified_name not in seen_variables:
                    seen_variables.add(var.qualified_name)
                    self.variables.append(var)
            # Deux surcharges portent le meme nom : c'est la signature qui
            # identifie une fonction, pas son nom qualifie.
            for fn in self._functions_of.pop(full, []):
                if fn.signature not in seen_functions:
                    seen_functions.add(fn.signature)
                    self.functions.append(fn)

        if cache is not None:
            cache.flush()

        if not self.report.parsed and self.report.failures:
            raise IntrospectionError(
                "Aucun header n'a pu etre parse :\n  %s"
                % "\n  ".join(self.report.lines(verbose=True)))

        structs, ecartes = model.select_types(
            [merged[name] for name in order], self.include_types, self.exclude_types)
        self.report.filtered = ecartes
        for s in structs:
            for f, _ in s.walk():
                if f.is_flexible:
                    self.report.variable_size.append(
                        "%s : %s" % (s.name, f.access_path.split(".", 1)[-1]))
        self.functions, ecartees = model.select_functions(
            self.functions, [s.name for s in structs],
            self.include_types, self.exclude_types)
        self.report.skipped_functions += [(sig, "ecartee par le filtre de types")
                                          for sig in ecartees]
        return structs

    @staticmethod
    def _describe_failure(exc: Exception) -> str:
        # Quand castxml echoue, pygccxml ne remonte que l'absence du XML de
        # sortie. Les vraies erreurs de compilation sont deja sur stderr.
        if isinstance(exc, RuntimeError) and "xml file does not exist" in str(exc):
            return "castxml a echoue, voir ses erreurs de compilation ci-dessus"
        return "%s: %s" % (type(exc).__name__, exc)

    def parse_one(self, full: str, cache=None) -> List[model.Struct]:
        """Parse un seul header. Sert aussi de point d'entree pour les tests."""
        decls = self._read_declarations(full, cache)
        global_ns = declarations.get_global_namespace(decls)
        self._variables_of[full] = [self.build_variable(v)
                                    for v in self._root_variables(global_ns, full)]
        classes = self._root_classes(global_ns, full)
        functions = [self.build_function(f)
                     for f in self._root_functions(global_ns, full)]
        for cls in classes:
            owner = _qualified_name(cls)
            functions += [self.build_function(m, owner=owner) for m in self._methods(cls)]
        self._functions_of[full] = functions
        return [self.build_struct(cls) for cls in classes]

    # -- variables globales --------------------------------------------------
    def _root_variables(self, global_ns, header_full: str):
        """Variables de namespace declarees dans le header (ou root_globs).

        Ecartees : les 'static', a liaison interne, dont chaque unite de
        compilation a sa copie ; les membres de classe, qui sont des champs.
        Gardees : 'extern', 'inline', et les constantes, en lecture seule.
        """
        target = _norm(header_full)
        patterns = self._root_patterns()
        out = []
        for var in global_ns.variables(allow_empty=True, recursive=True):
            if not isinstance(var.parent, declarations.namespace_t) or not var.name:
                continue
            loc = getattr(var, "location", None)
            if loc is None:
                continue
            where = _norm(loc.file_name)
            if where != target and not self._matches(where, patterns):
                continue
            if getattr(var.type_qualifiers, "has_static", False):
                continue
            out.append(var)
        out.sort(key=_qualified_name)
        return out

    def build_variable(self, var) -> model.Variable:
        qualified = _qualified_name(var)
        fld = self._build_field(var, base_offset=0, path="", depth=0, seen=(),
                                is_static=False)
        fld.offset = fld.abs_offset = 0
        # Chemin d'acces : le nom qualifie, puis celui des enfants.
        self._reroot(fld, qualified)
        t = declarations.remove_alias(var.decl_type)
        return model.Variable(
            name=var.name,
            qualified_name=qualified,
            field=fld,
            is_const=declarations.is_const(t),
            header=getattr(getattr(var, "location", None), "file_name", ""),
        )

    @staticmethod
    def _reroot(fld: model.Field, path: str):
        """Remplace le prefixe '.nom' des chemins d'acces par path."""
        old = fld.access_path
        stack = [fld]
        while stack:
            f = stack.pop()
            if f.access_path.startswith(old):
                f.access_path = path + f.access_path[len(old):]
            stack.extend(f.children)

    # -- fonctions ------------------------------------------------------------
    def _root_functions(self, global_ns, header_full: str):
        """Fonctions libres declarees dans le header (ou root_globs).

        Ecartes ici ce qui n'est pas une fonction nommee ordinaire : operateurs,
        qui demanderaient une correspondance vers les methodes speciales de
        Python, et declarations fabriquees par le compilateur. Les gabarits non
        instancies ne sont de toute facon pas dans le XML. Ce qui est present
        mais non liable, une fonction variadique par exemple, reste dans le
        modele : c'est au generateur de dire pourquoi il l'ecarte, et a
        'scry dump' de montrer l'API telle qu'elle est.
        """
        target = _norm(header_full)
        patterns = self._root_patterns()
        out = []
        for fn in global_ns.free_functions(allow_empty=True, recursive=True):
            if not isinstance(fn.parent, declarations.namespace_t) or not fn.name:
                continue
            if self._is_operator(fn) or fn.is_artificial:
                continue
            loc = getattr(fn, "location", None)
            if loc is None:
                continue
            where = _norm(loc.file_name)
            if where != target and not self._matches(where, patterns):
                continue
            out.append(fn)
        out.sort(key=lambda f: (_qualified_name(f), f.decl_string))
        return out

    def _methods(self, cls):
        """Methodes d'une classe racine, hors operateurs et hors fabriquees.

        Constructeurs et destructeurs ne sont pas des member_functions et ne
        sont donc pas ici : py::init<>() suffit aux bindings. Les methodes non
        publiques suivent include_non_public, comme les membres : on ne peut de
        toute facon pas les nommer hors de la classe.
        """
        try:
            members = cls.member_functions(allow_empty=True, recursive=False)
        except Exception:
            return []
        out = []
        for m in members:
            if not m.name or self._is_operator(m) or m.is_artificial:
                continue
            access = str(getattr(m, "access_type", None) or "public")
            if access != "public" and not self.cfg.include_non_public:
                continue
            out.append(m)
        out.sort(key=lambda f: (f.name, f.decl_string))
        return out

    @staticmethod
    def _is_operator(fn) -> bool:
        return isinstance(fn, declarations.operator_t) or fn.name.startswith("operator")

    def build_function(self, fn, owner: str = "") -> model.Function:
        args = []
        for i, arg in enumerate(fn.arguments):
            if arg.decl_type.decl_string == "...":     # l'ellipse n'est pas un argument
                continue
            args.append(model.Argument(
                name=arg.name or "arg%d" % i,
                type=self._type_ref(arg.decl_type),
                default=str(arg.default_value or ""),
            ))
        virtuality = str(getattr(fn, "virtuality", None) or "not virtual")
        return model.Function(
            name=fn.name,
            qualified_name=_qualified_name(fn),
            returns=self._type_ref(fn.return_type),
            args=args,
            owner=owner,
            is_inline=bool(getattr(fn, "has_inline", False)),
            is_static=bool(getattr(fn, "has_static", False)),
            is_const=bool(getattr(fn, "has_const", False)),
            is_virtual=virtuality != "not virtual",
            is_variadic=bool(getattr(fn, "has_ellipsis", False)),
            access=str(getattr(fn, "access_type", None) or "public"),
            doc=self._doc(fn),
            header=getattr(getattr(fn, "location", None), "file_name", ""),
        )

    def _type_ref(self, decl_type) -> model.TypeRef:
        """TypeRef d'un type de signature, sans descendre dans ses membres.

        Un argument n'a ni offset ni enfants : seules sa nature et son nom
        qualifie comptent, pour choisir la liaison et l'indication de type.
        On decrit donc le type NU, apres const, reference, pointeur et
        tableau, et on garde a part l'ecriture exacte du compilateur, seule
        capable de lever une surcharge.
        """
        ref = model.TypeRef(cpp=decl_type.decl_string)
        t = declarations.remove_alias(decl_type)
        if declarations.is_const(t) or declarations.is_volatile(t):
            ref.is_const = declarations.is_const(t)
            t = _remove_cv(t)
        if declarations.is_reference(t):
            ref.is_reference = True
            t = _remove_cv(declarations.remove_alias(
                declarations.remove_reference(t)))
        while declarations.is_array(t):
            # Un tableau en argument decroit en pointeur : c'est ainsi qu'il
            # se comporte a l'appel, et c'est ce qu'il faut dire au stub.
            ref.is_array = True
            ref.is_pointer = True
            t = _remove_cv(declarations.remove_alias(
                declarations.array_item_type(t)))
        while declarations.is_pointer(t):
            ref.is_pointer = True
            t = _remove_cv(declarations.remove_alias(
                declarations.remove_pointer(t)))
        if declarations.is_const(t):
            ref.is_const = True
            t = _remove_cv(t)
        if declarations.is_void(t):
            return ref
        ref.base = self._bare_field("", t)
        return ref

    def _bare_field(self, name: str, t) -> model.Field:
        """Field decrivant un type SANS descendre dans ses membres.

        Sert la ou l'on veut l'identite d'un type et non son contenu : un
        argument, un retour. La profondeur est poussee a un cran de la limite,
        ce qui renseigne nature, taille, nom qualifie et valeurs d'enum puis
        s'arrete au bord de la classe ; le drapeau 'truncated' qui en resulte
        ne dirait rien d'utile et est efface.
        """
        fld = model.Field(name=name, type_name=t.decl_string, kind=model.UNKNOWN)
        self._describe_type(fld, t, depth=max(self.cfg.max_depth - 1, 0), seen=())
        fld.truncated = ""
        return fld

    def _open_cache(self):
        """Cache pygccxml, un fichier par configuration de compilateur.

        La signature de cache de pygccxml ignore compiler_path, or c'est par
        lui que passent /std: et [castxml] cl_flags, et elle ignore INCLUDE,
        qui porte la STL du toolset. Sans ce suffixe, passer cl_flags a /MDd
        resservirait le layout release en cache, sans aucun signal.
        """
        cache_file = self.cfg.cache_file
        if not cache_file:
            return None
        # CACHE_FORMAT invalide les caches ecrits avant que les declarations
        # ne portent l'offset de leurs bases.
        # castxml lui-meme : pygccxml ne signe que son chemin, et une autre version au
        # meme endroit (pip install -U castxml) peut lire autrement le meme header.
        key = "|".join((
            CACHE_FORMAT,
            str(getattr(self.xml_config(), "compiler_path", "") or ""),
            os.environ.get("INCLUDE", ""),
            _file_stamp(getattr(self.xml_config(), "xml_generator_path", "") or ""),
        ))
        base, ext = os.path.splitext(str(cache_file))
        path = "%s.%s%s" % (base, hashlib.sha1(key.encode("utf-8")).hexdigest()[:10], ext)
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        return _CountingCache(path)

    def _read_declarations(self, full: str, cache=None):
        """Lit un header sans passer par project_reader_t.

        Voir l'explication en tete de module : la phase de fusion de
        project_reader_t plante sur la STL et ne sert qu'au multi-fichiers,
        que l'on gere nous-memes plus haut. On refait donc les deux etapes
        utiles, jointure des declarations par namespace et liaison des
        typedefs, et on omet la fusion de hierarchie ainsi que la reliaison
        des types declares, qui n'ont d'objet que dans le cas multi-fichiers.
        """
        reader = source_reader.source_reader_t(self.xml_config(), cache, None)
        decls = reader.read_file(full)

        for ns in decls:
            if isinstance(ns, declarations.namespace_t):
                declarations_joiner.join_declarations(ns)
        declarations_joiner.bind_aliases(declarations.make_flatten(decls))
        return decls

    # -- fusion --------------------------------------------------------------
    def _merge(self, merged: Dict[str, model.Struct], order: List[str],
               struct: model.Struct, source: str):
        """Insere une Struct dans le modele fusionne.

        Un meme type vu depuis deux headers doit donner un seul noeud. S'il
        donne deux layouts differents, on garde le premier et on le signale :
        c'est une divergence d'ABI, pas un doublon anodin.
        """
        existing = merged.get(struct.name)
        if existing is None:
            merged[struct.name] = struct
            order.append(struct.name)
            return

        if self._same_layout(existing, struct):
            self.report.duplicates.append(
                "%s, defini dans %s, atteint aussi via %s"
                % (struct.name, os.path.basename(struct.header or ""),
                   os.path.basename(source)))
            return

        self.report.conflicts.append(
            "%s : sizeof=%s via %s, sizeof=%s via %s. "
            "Layouts divergents, le premier est conserve."
            % (struct.name, existing.size, os.path.basename(existing.header or ""),
               struct.size, os.path.basename(struct.header or "")))

    @staticmethod
    def _same_layout(a: model.Struct, b: model.Struct) -> bool:
        if a.size != b.size or a.align != b.align:
            return False
        # Type et bits compris : un 'int x : 3' devenu 'unsigned x : 5' au meme
        # offset change la lecture sans changer ni nom, ni offset, ni taille.
        def sig(s):
            return [(f.name, f.abs_offset, f.size, f.type_name, f.bit_offset, f.bit_width)
                    for f, _ in s.walk()]
        return sig(a) == sig(b)

    # -- selection des racines ----------------------------------------------
    def _root_classes(self, global_ns, header_full: str):
        """Classes retenues comme racines pour ce header.

        Sont retenues celles definies dans le header lui-meme, plus celles
        dont le fichier correspond a [introspection] root_globs. Sans ce
        second filtre, les types apportes par les repertoires d'include
        resteraient invisibles ; avec un motif trop large, on remonterait
        toute la STL.
        """
        target = _norm(header_full)
        # normcase des deux cotes : sous Windows il abaisse la casse, ailleurs
        # il est neutre. Melanger normcase et lower() casse la comparaison sur
        # les systemes sensibles a la casse.
        patterns = self._root_patterns()

        out = []
        for cls in global_ns.classes(allow_empty=True):
            loc = getattr(cls, "location", None)
            if loc is None:
                continue
            where = _norm(loc.file_name)
            if where != target and not self._matches(where, patterns):
                continue
            # Ecarter les types imbriques et anonymes : ce sont des enfants,
            # ils seront visites lors de la descente dans leur parent.
            if not isinstance(cls.parent, declarations.namespace_t):
                continue
            if not cls.name:
                continue
            out.append(cls)

        out.sort(key=_qualified_name)
        return out

    def _root_patterns(self) -> List[str]:
        # normcase des deux cotes : sous Windows il abaisse la casse, ailleurs
        # il est neutre.
        return [os.path.normcase(os.path.abspath(p)) if os.path.isabs(p)
                else os.path.normcase(p.replace("/", os.sep))
                for p in self.root_globs]

    @staticmethod
    def _matches(path: str, patterns: Sequence[str]) -> bool:
        for pattern in patterns:
            if fnmatch.fnmatch(path, pattern):
                return True
            # Motif relatif : on teste aussi la fin du chemin, pour que
            # "inc/*.h" attrape D:\proj\inc\truc.h sans chemin absolu.
            if not os.path.isabs(pattern) and fnmatch.fnmatch(
                    path, "*" + os.sep + pattern):
                return True
        return False

    # -- construction du modele ---------------------------------------------
    def build_struct(self, cls) -> model.Struct:
        struct = model.Struct(
            name=_qualified_name(cls),
            kind=str(cls.class_type),
            size=_int_or_none(getattr(cls, "byte_size", None)),
            align=_int_or_none(getattr(cls, "byte_align", None)),
            header=getattr(getattr(cls, "location", None), "file_name", ""),
            is_polymorphic=self._is_polymorphic(cls),
            inline_constructible=self._inline_constructible(cls),
            doc=self._doc(cls),
        )
        struct.fields = self._members(cls, base_offset=0, path="obj",
                                      depth=0, seen=(self._key(cls),))
        return struct

    def _is_polymorphic(self, cls) -> bool:
        """Methode virtuelle propre ou heritee, ou base virtuelle."""
        # Destructeurs et operateurs compris : 'virtual ~T();' suffit a
        # rendre un type polymorphe, et n'est pas un member_function_t.
        for m in cls.declarations:
            if isinstance(m, declarations.calldef_t) and getattr(m, "virtuality", None):
                if str(m.virtuality) != "not virtual":
                    return True
        layout = castxml_bases.base_layout(cls)
        if any(b.is_virtual for b in layout):
            return True
        return any(self._is_polymorphic(b.related_class) for b in getattr(cls, "bases", []))

    def _is_empty(self, cls) -> bool:
        """Classe sans donnee ni vtable : l'optimisation de base vide lui
        donne 0 octet dans la classe derivee, malgre son sizeof de 1."""
        if self._is_polymorphic(cls):
            return False
        if any(not getattr(v.type_qualifiers, "has_static", False)
               for v in cls.variables(allow_empty=True, recursive=False)):
            return False
        return all(self._is_empty(b.related_class) for b in getattr(cls, "bases", []))

    @property
    def include_bases(self) -> bool:
        return self.cfg.get_bool("introspection", "include_bases", True)

    def _bases(self, cls, base_offset: int, path: str, depth: int,
               seen: Tuple[str, ...]) -> List[model.Field]:
        """Un Field de nature BASE par classe de base, ses membres en enfants.

        Les membres herites s'atteignent par le meme chemin que ceux de la
        classe derivee : access_path reste celui du parent pour les enfants.
        Une base vide est omise, elle n'occupe aucun octet. Une base
        virtuelle n'a pas d'offset constant : elle est signalee sans etre
        placee.
        """
        infos = list(getattr(cls, "bases", []) or [])
        if not infos or not self.include_bases:
            return []
        layout = castxml_bases.base_layout(cls)
        out = []
        for i, info in enumerate(infos):
            decl = info.related_class
            access = str(info.access_type) if info.access_type else "public"
            if access != "public" and not self.cfg.include_non_public:
                continue
            if not isinstance(decl, declarations.class_t) or self._is_empty(decl):
                continue
            where = layout[i] if layout else None
            fld = model.Field(
                name="",
                type_name=_qualified_name(decl),
                kind=model.BASE,
                access_path="static_cast<const %s&>(%s)" % (_qualified_name(decl), path),
                size=_int_or_none(getattr(decl, "byte_size", None)),
                access=access,
                is_polymorphic=self._is_polymorphic(decl),
            )
            if where is None or where.is_virtual or where.offset is None:
                fld.truncated = "virtual" if where is not None and where.is_virtual else "offset"
                fld.size = None
                out.append(fld)
                continue
            fld.offset = where.offset
            fld.abs_offset = base_offset + where.offset
            key = self._key(decl)
            if key in seen:
                fld.truncated = "cycle"
            elif depth + 1 >= self.cfg.max_depth:
                fld.truncated = "depth"
            else:
                fld.children = self._members(decl, base_offset=fld.abs_offset, path=path,
                                             depth=depth + 1, seen=seen + (key,))
            out.append(fld)
        return out

    def _inline_constructible(self, cls, seen: Tuple[str, ...] = ()) -> bool:
        """Construire cls par defaut ne demande-t-il que du code du header ?

        Un constructeur declare dans la classe sans corps, 'Foo();', est
        defini dans la bibliotheque du tiers : l'appeler depuis le visualiseur
        echouerait a l'edition des liens. castxml marque inline les
        constructeurs implicites, '= default' et definis dans la classe.
        Recursif sur les bases et les membres, tableaux compris : un
        std::array ou un std::pair d'un tel type l'appelle aussi, pas un
        std::vector, qui ne construit rien. Une definition inline placee apres
        la classe n'est pas vue : le resultat est alors prudent, pas faux.
        """
        key = self._key(cls)
        if key in seen:
            return True
        cache = self.__dict__.setdefault("_ctor_cache", {})
        if key in cache:
            return cache[key]
        seen = seen + (key,)

        ok = True
        try:
            ctors = cls.constructors(allow_empty=True, recursive=False)
        except Exception:
            ctors = []
        for ct in ctors:
            if not ct.required_args and not ct.is_artificial and not ct.has_inline:
                ok = False
        # L'instance est statique : son destructeur est appele a la sortie. Et
        # une methode virtuelle definie hors du header porte la vtable dans la
        # bibliotheque du tiers : la construire demanderait ce symbole.
        for m in cls.declarations:
            if not isinstance(m, declarations.calldef_t) or m.is_artificial or m.has_inline:
                continue
            virtuality = str(getattr(m, "virtuality", "not virtual"))
            if isinstance(m, declarations.destructor_t) or virtuality == "virtual":
                ok = False
        if ok:
            for base in getattr(cls, "bases", []):
                if not self._inline_constructible(base.related_class, seen):
                    ok = False
                    break
        if ok:
            for var in cls.variables(allow_empty=True, recursive=False):
                if getattr(var.type_qualifiers, "has_static", False):
                    continue
                t = _remove_cv(declarations.remove_alias(var.decl_type))
                while declarations.is_array(t):
                    t = _remove_cv(declarations.remove_alias(
                        declarations.array_item_type(t)))
                # is_class() repond vrai sur un pointeur vers une classe : un
                # pointeur ne construit rien, il faut l'ecarter d'abord.
                if declarations.is_pointer(t) or declarations.is_reference(t) \
                        or not declarations.is_class(t):
                    continue
                if not self._inline_constructible(
                        declarations.class_traits.get_declaration(t), seen):
                    ok = False
                    break
        cache[key] = ok
        return ok

    def _key(self, decl) -> str:
        # decl_string d'un type anonyme renvoie le nom du parent : deux types
        # anonymes distincts partageraient la meme cle et le garde-fou
        # anti-cycle les couperait a tort.
        if not getattr(decl, "name", ""):
            return "anonyme@%d" % id(decl)
        try:
            return decl.decl_string
        except Exception:
            return "%s@%d" % (decl.name, id(decl))

    def _members(self, cls, base_offset: int, path: str, depth: int,
                 seen: Tuple[str, ...]) -> List[model.Field]:
        fields = self._bases(cls, base_offset, path, depth, seen)
        try:
            variables = cls.variables(allow_empty=True, recursive=False)
        except Exception:
            return fields

        for var in variables:
            is_static = bool(getattr(var.type_qualifiers, "has_static", False))
            if is_static and not self.cfg.include_static:
                continue
            # 'int : 3;' : des bits de bourrage, pas une donnee. Le C++ ne sait ni les lire ni
            # les nommer ; ils devenaient un champ '<struct@8>' a la valeur sans signification.
            if not var.name and getattr(var, "bits", None) is not None:
                continue
            access = getattr(var, "access_type", None)
            access = str(access) if access is not None else "public"
            if access != "public" and not self.cfg.include_non_public:
                continue
            fld = self._build_field(var, base_offset, path, depth, seen, is_static)
            fld.access = access
            fields.append(fld)
        return fields

    def _build_field(self, var, base_offset: int, path: str, depth: int,
                     seen: Tuple[str, ...], is_static: bool) -> model.Field:
        raw_offset = 0.0 if is_static else float(getattr(var, "byte_offset", 0.0) or 0.0)
        byte_offset = int(raw_offset)
        bit_width = getattr(var, "bits", None)
        bit_offset = None
        if bit_width is not None:
            total_bits = int(round(raw_offset * 8))
            byte_offset = total_bits // 8
            bit_offset = total_bits % 8

        access_path = "%s.%s" % (path, var.name) if var.name else path

        fld = model.Field(
            name=var.name,
            type_name=var.decl_type.decl_string,
            kind=model.UNKNOWN,
            offset=byte_offset,
            abs_offset=base_offset + byte_offset,
            access_path=access_path,
            bit_width=bit_width,
            bit_offset=bit_offset,
            is_static=is_static,
            doc=self._doc(var),
        )
        self._describe_type(fld, var.decl_type, depth, seen)
        return fld

    def _describe_type(self, fld: model.Field, decl_type, depth: int, seen: Tuple[str, ...]):
        """Renseigne kind, size et enfants a partir du type pygccxml."""
        # remove_alias reconstruit le type et perd byte_size : on lit la taille
        # sur le type d'origine d'abord, puis sur le type resolu en secours.
        size = _int_or_none(getattr(decl_type, "byte_size", None))

        t = declarations.remove_alias(decl_type)
        if declarations.is_const(t) or declarations.is_volatile(t):
            fld.is_const = declarations.is_const(t)
            t = _remove_cv(t)

        if not size:
            size = _int_or_none(getattr(t, "byte_size", None))
        fld.size = size if size else None

        # --- pointeur sur membre --------------------------------------------
        if self._is_member_pointer(t):
            # Pas une adresse : un decalage, ou une fonction et ses corrections. Un bloc
            # d'octets de la bonne taille, que personne ne lira comme un pointeur.
            fld.size = self._member_pointer_size(t.base)
            return

        # --- tableau --------------------------------------------------------
        # is_array() repond vrai sur une reference a un tableau, qui n'est qu'une adresse.
        if declarations.is_array(t) and not declarations.is_reference(t):
            item = declarations.array_item_type(t)
            length = _int_or_none(declarations.array_size(t))
            fld.kind = model.ARRAY
            fld.array_len = length
            fld.elem_type = item.decl_string
            item_size = self._sizeof(item)
            if item_size is not None and length is not None:
                fld.size = item_size * length
            # On ne deplie pas les elements : un char[50] ferait 50 noeuds.
            sub = model.Field(
                name="[]",
                type_name=item.decl_string,
                kind=model.UNKNOWN,
                offset=0,
                abs_offset=fld.abs_offset,
                access_path="%s[0]" % fld.access_path,
            )
            self._describe_type(sub, item, depth + 1, seen)
            # Un pointeur n'a pas de byte_size dans pygccxml hors d'une variable :
            # 'int* p[2]' restait sans taille. L'element decrit, lui, la connait.
            if fld.size is None and sub.size and length is not None:
                fld.size = sub.size * length
            if sub.kind in model.AGGREGATES and sub.children:
                fld.children = [sub]
            else:
                fld.elem_type = sub.type_name
            # Nature de l'element le plus interieur, et son enum le cas echeant :
            # 'Mode m[3]' ne doit pas devenir un tableau d'int faute de la savoir.
            fld.elem_kind = sub.elem_kind if sub.kind == model.ARRAY else sub.kind
            if fld.elem_kind == model.ENUM:
                fld.enum_items = list(sub.enum_items)
                fld.enum_values = list(sub.enum_values)
                fld.enum_type = sub.enum_type
                fld.enum_base = sub.enum_base
            return

        # --- pointeur -------------------------------------------------------
        if declarations.is_pointer(t) or declarations.is_reference(t):
            fld.kind = model.POINTER
            fld.size = size or None
            if fld.size:
                self._pointer_size = fld.size
            elif not declarations.is_reference(t):
                fld.size = self._pointer_size
            # Classe pointee, sans y descendre : les bindings peuvent alors
            # rendre une vue typee sur l'objet pointe plutot qu'une adresse.
            pointee = _remove_cv(declarations.remove_alias(
                declarations.remove_reference(declarations.remove_pointer(t))))
            if declarations.is_class(pointee) and not declarations.is_pointer(pointee):
                try:
                    fld.qualified_type = _qualified_name(
                        declarations.class_traits.get_declaration(pointee))
                except Exception:
                    pass
            if not self.cfg.follow_pointers:
                fld.truncated = "pointer"
                return
            pointee = declarations.remove_reference(declarations.remove_pointer(t))
            pointee = _remove_cv(declarations.remove_alias(pointee))
            if declarations.is_class(pointee):
                self._descend_class(fld, pointee, depth, seen)
            return

        # --- enum -----------------------------------------------------------
        if declarations.is_enum(t):
            fld.kind = model.ENUM
            try:
                enum_decl = declarations.enum_declaration(t)
                fld.enum_items = [(name, int(value)) for name, value in enum_decl.values]
                fld.enum_values = [name for name, _ in fld.enum_items]
                fld.enum_type = _qualified_name(enum_decl)
                fld.enum_base = castxml_bases.underlying_type(enum_decl)
                fld.qualified_type = fld.enum_type
                fld.type_name = enum_decl.name or fld.type_name
            except Exception:
                pass
            return

        # --- classe, struct, union -------------------------------------------
        if declarations.is_class(t) or declarations.is_class_declaration(t):
            self._descend_class(fld, t, depth, seen)
            self._describe_container(fld, t, depth, seen)
            self._describe_atomic(fld, t, depth, seen)
            return

        # --- fondamental ------------------------------------------------------
        if declarations.is_fundamental(t):
            fld.kind = model.FUNDAMENTAL
            # 'typedef float Vitesse;' : type_name est l'alias, que rien d'autre ne relie a float.
            if t.decl_string != model.canonical_type(fld.type_name, fld.size):
                fld.base_type = t.decl_string
            return

        fld.kind = model.UNKNOWN

    @staticmethod
    def _is_member_pointer(t) -> bool:
        return isinstance(t, declarations.pointer_t) and isinstance(
            t.base, (declarations.member_variable_type_t, declarations.member_function_type_t))

    def _member_pointer_size(self, member) -> int:
        """Taille de 'int P::*' ou 'void (P::*)()', que castxml n'ecrit pas.

        Itanium (gcc, clang) : un ptrdiff_t, ou deux mots pour une methode. Microsoft : cela
        depend de l'heritage de la classe, un entier de plus par correction possible (memes
        regles que clang, MicrosoftCXXABI). Le sizeof des assertions d'ABI le verifie.
        """
        word = self._pointer_size
        method = isinstance(member, declarations.member_function_type_t)
        if self.cfg.compiler != "msvc":
            return 2 * word if method else word
        cls = declarations.remove_alias(member.base if not method else member.class_inst)
        cls = getattr(cls, "declaration", cls)
        if not isinstance(cls, declarations.class_t):
            ints = 3                        # classe incomplete : tout est possible
        elif any(b.is_virtual for c in self._with_bases(cls) for b in castxml_bases.base_layout(c)):
            ints = 2 if method else 1
        else:
            ints = 1 if method and self._has_multiple_bases(cls) else 0
        if not method:
            return 4 + 4 * min(ints, 2)
        size = word + 4 * ints
        return (size + word - 1) // word * word

    def _with_bases(self, cls):
        yield cls
        for info in getattr(cls, "bases", []) or []:
            for c in self._with_bases(info.related_class):
                yield c

    def _has_multiple_bases(self, cls) -> bool:
        while getattr(cls, "bases", None):
            if len(cls.bases) > 1:
                return True
            base = cls.bases[0].related_class
            if self._is_polymorphic(cls) and not self._is_polymorphic(base):
                return True                 # le vptr ajoute decale la base
            cls = base
        return False

    def _describe_container(self, fld: model.Field, t, depth: int, seen: Tuple[str, ...]):
        """Reconnait un std::vector et decrit son element.

        Le type de l'element est lu sur le typedef 'value_type' de la classe,
        et non devine en decoupant '<...>' : c'est le compilateur qui repond,
        y compris quand l'allocateur ou un alias brouille l'ecriture. En
        Python embarque, meme processus, data() et size() sont parfaitement
        lisibles ; c'est ce qui rend un vector exposable alors que son contenu
        n'est pas dans la structure.

        L'element est decrit ENTIEREMENT, membres compris, avec des offsets
        comptes depuis son propre debut. C'est ce qui permet d'exposer un
        std::vector<Truc> dont Truc n'apparait nulle part ailleurs : un type
        imbrique, par exemple, que rien d'autre ne ferait entrer dans le
        modele. Ces offsets ne sont pas ceux d'un membre de la structure
        englobante, et l'element n'est pas dans son parcours : un vector ne
        place pas son contenu.
        """
        decl = self._container_decl(t)
        if decl is None or not str(getattr(decl, "name", "")).startswith("vector<"):
            return
        if _qualified_name(getattr(decl, "parent", None) or decl) != "std":
            return
        value_type = None
        for member in getattr(decl, "declarations", []) or []:
            if isinstance(member, declarations.typedef_t) and member.name == "value_type":
                value_type = _remove_cv(
                    declarations.remove_alias(member.decl_type))
                break
        if value_type is None:
            return
        fld.container = "vector"
        elem = model.Field(name="[]", type_name=value_type.decl_string, kind=model.UNKNOWN,
                           access_path="%s[0]" % fld.access_path)
        self._describe_type(elem, value_type, depth + 1, seen)
        fld.elem = elem

    def _describe_atomic(self, fld: model.Field, t, depth: int, seen: Tuple[str, ...]):
        """Reconnait un std::atomic<T> et decrit sa valeur, un T a la meme place.

        Ses membres sont prives : sans cela, un compteur 'std::atomic<uint32_t> seq' de
        structure partagee n'etait qu'un bloc d'octets pour l'IHM et le .rvndesc. Le type
        de la valeur vient du typedef value_type (de la classe ou de l'une de ses bases :
        libstdc++ le declare dans __atomic_base). Seulement quand std::atomic<T> a la
        taille de T, c'est-a-dire sans verrou : c'est alors T qui occupe ces octets.
        """
        decl = self._container_decl(t)
        if decl is None or not str(getattr(decl, "name", "")).startswith("atomic<"):
            return
        if _qualified_name(getattr(decl, "parent", None) or decl) != "std":
            return
        value_type = self._value_type(decl, ())
        if value_type is None:
            return
        value = model.Field(name=fld.name, type_name=value_type.decl_string, kind=model.UNKNOWN,
                            offset=fld.offset, abs_offset=fld.abs_offset,
                            access_path=fld.access_path)
        self._describe_type(value, value_type, depth + 1, seen)
        if value.size != fld.size or value.kind not in (model.FUNDAMENTAL, model.ENUM,
                                                        model.POINTER):
            return
        fld.container = "atomic"
        fld.elem = value
        # Ses bases (MSVC : _Atomic_integral_facade...) et son stockage prive sont des
        # internes de la STL : la valeur les remplace, sinon le .rvndesc y voyait une struct.
        fld.children = []

    def _value_type(self, decl, seen: Tuple[int, ...]):
        if id(decl) in seen:
            return None
        for member in getattr(decl, "declarations", []) or []:
            if isinstance(member, declarations.typedef_t) and member.name == "value_type":
                return _remove_cv(declarations.remove_alias(member.decl_type))
        for base in getattr(decl, "bases", []) or []:
            found = self._value_type(base.related_class, seen + (id(decl),))
            if found is not None:
                return found
        return None

    @staticmethod
    def _container_decl(t):
        try:
            decl = declarations.class_traits.get_declaration(t)
        except Exception:
            return None
        return decl if isinstance(decl, declarations.class_t) else None

    def _descend_class(self, fld: model.Field, t, depth: int, seen: Tuple[str, ...]):
        try:
            decl = declarations.class_traits.get_declaration(t)
        except Exception:
            try:
                decl = declarations.class_declaration_traits.get_declaration(t)
            except Exception:
                fld.kind = model.CLASS
                fld.truncated = "opaque"
                return

        # Type incomplet : declare mais jamais defini.
        if not isinstance(decl, declarations.class_t):
            fld.kind = model.CLASS
            fld.truncated = "opaque"
            return

        fld.kind = str(decl.class_type)
        fld.is_polymorphic = self._is_polymorphic(decl)
        fld.is_anonymous = not decl.name
        if fld.is_anonymous:
            fld.type_name = "<%s anonyme>" % fld.kind
        else:
            fld.type_name = decl.name
            fld.qualified_type = _qualified_name(decl)
        fld.size = _int_or_none(getattr(decl, "byte_size", None)) or fld.size

        key = self._key(decl)
        if key in seen:
            fld.truncated = "cycle"
            return
        if depth + 1 >= self.cfg.max_depth:
            fld.truncated = "depth"
            return

        fld.children = self._members(
            decl,
            base_offset=fld.abs_offset,
            path=fld.access_path,
            depth=depth + 1,
            seen=seen + (key,),
        )

    def _sizeof(self, t) -> Optional[int]:
        direct = _int_or_none(getattr(t, "byte_size", None))
        if direct:
            return direct
        t = _remove_cv(declarations.remove_alias(t))
        size = _int_or_none(getattr(t, "byte_size", None))
        if size:
            return size
        if declarations.is_array(t):
            item = self._sizeof(declarations.array_item_type(t))
            length = _int_or_none(declarations.array_size(t))
            if item is not None and length is not None:
                return item * length
            return None
        if declarations.is_class(t):
            try:
                return _int_or_none(declarations.class_traits.get_declaration(t).byte_size)
            except Exception:
                return None
        return None


# ---------------------------------------------------------------------------
# API de commodite
# ---------------------------------------------------------------------------
def parse_header(headers=None, cfg: Optional[Config] = None) -> List[model.Struct]:
    return Introspector(cfg).parse(headers)


def index_by_name(structs: Iterable[model.Struct]) -> Dict[str, model.Struct]:
    return dict((s.name, s) for s in structs)
