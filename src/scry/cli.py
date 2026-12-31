"""Acces en ligne de commande, sans OpenGL ni ImGui.

Indispensable pour deboguer la chaine castxml sans dependre du rendu, et pour
brancher Scry dans un build ou une CI.

    scry check                       verifie la configuration et l'outillage
    scry dump                        affiche l'arbre des structures
    scry gen                         ecrit le header C++ d'introspection
    scry json modele.json            exporte le modele, plateforme comprise
    scry diff ref.json [autre.json]  compare au modele de reference, code 1 si l'ABI a change
    scry ui                          visualiseur ImGui
    scry verify                      compile les assertions ABI (cl, g++, clang++), par profil
    scry viewer --run                compile et lance le visualiseur C++ natif
    scry producer --run              compile et lance le producteur en memoire partagee
    scry watch                       affiche en continu les valeurs publiees
    scry cache [--clear]             le cache de parsing : ou, combien ; --clear le vide

Selection des headers, cumulables et acceptant les motifs glob :

    scry dump -H Data/a.h -H Data/b.h
    scry dump -H "Data/**/*.h"
    scry dump                        utilise [paths] headers de scry.ini

Sans -H, ce sont [paths] headers puis, a defaut, [paths] header qui servent.
"""

import argparse
import configparser
import os
import sys

from scry.config import load_config
from scry.parsing.introspect import Introspector


def _print_report(introspector, verbose):
    """Incidents de parsing, sur stderr pour ne pas polluer une sortie piped."""
    lines = introspector.report.lines(verbose=verbose)
    if not lines:
        return
    print(file=sys.stderr)
    for line in lines:
        print(line, file=sys.stderr)


def _exit_code(introspector):
    """1 si le modele est incomplet (header en echec) ou incoherent (conflit).

    La sortie est ecrite quand meme, mais une CI ne doit pas la prendre pour bonne.
    """
    return 0 if introspector.report.ok else 1


def _introspector(args, cfg):
    """Introspector configure, avec le filtre de types de la ligne de commande."""
    return Introspector(cfg, include_types=getattr(args, "type", None),
                        exclude_types=getattr(args, "exclude_type", None))


def cmd_cache(args, cfg):
    """Cache de parsing (piste E1) : actif par defaut, un fichier par compilateur et
    options. Le vider ne casse rien : le prochain parsing relance castxml."""
    from scry.parsing.introspect import cache_files
    if cfg.cache_file is None:
        print("Cache de parsing coupe ([paths] cache = off).")
        return 0
    files = cache_files(cfg)
    print("Cache de parsing : %s" % cfg.cache_file)
    total = 0
    for path in files:
        size = os.path.getsize(path)
        total += size
        print("  %s  %.1f Mo" % (os.path.basename(path), size / 1e6))
    if not files:
        print("  vide")
    if args.clear and files:
        for path in files:
            os.remove(path)
        print("Vide : %d fichier(s), %.1f Mo." % (len(files), total / 1e6))
    return 0


def cmd_check(args, cfg):
    print(cfg.describe())
    print()
    try:
        files = _introspector(args, cfg).resolve_headers(args.header)
        print("Headers (%d) :" % len(files))
        for path in files:
            print("  %s" % path)
    except Exception as exc:
        print("Headers : %s" % exc)
    print()

    if cfg.compiler == "msvc":
        from scry.parsing import msvc_env
        return msvc_env.main(cfg)
    from scry.parsing.msvc_env import MsvcNotFound, locate_castxml
    try:
        castxml, origin = locate_castxml(cfg)
    except MsvcNotFound as exc:
        print("[erreur] %s" % exc)
        return 1
    print("castxml : %s  (%s)" % (castxml, origin))
    return 0


def cmd_dump(args, cfg):
    introspector = _introspector(args, cfg)
    structs = introspector.parse(args.header)

    for s in structs:
        print("=== %s  %s  sizeof=%s  alignof=%s  padding=%s%s"
              % (s.name, s.kind, s.size, s.align, s.padding_bytes(),
                 "  polymorphe" if s.is_polymorphic else ""))
        if s.doc:
            print("    // %s" % s.doc)
        if args.verbose and s.header:
            print("    %s" % s.header)
        for field, depth in s.walk():
            note = ("  [%s]" % field.truncated) if field.truncated else ""
            if field.doc:
                note += "  // %s" % field.doc
            print("  %s%-24s %-24s %-12s @%-5s %s o%s"
                  % ("  " * depth, field.label(), field.type_name, field.kind,
                     field.abs_offset, field.size, note))
        print()

    if introspector.variables:
        print("=== variables globales")
        for v in introspector.variables:
            print("  %-32s %-24s %-12s %s o%s"
                  % (v.qualified_name, v.field.type_name, v.field.kind, v.field.size,
                     "  const" if v.is_const else ""))
        print()

    if introspector.functions:
        print("=== fonctions")
        for fn in introspector.functions:
            notes = [n for n, on in (("inline", fn.is_inline), ("static", fn.is_static),
                                     ("virtuelle", fn.is_virtual),
                                     ("variadique", fn.is_variadic)) if on]
            if not fn.is_inline:
                # Sans definition dans le header, le symbole est dans la
                # bibliotheque du tiers : les bindings ne la lient pas d'office.
                notes.append("declaree seulement")
            print("  %-60s %s" % (fn.signature, ", ".join(notes)))
            if fn.doc:
                print("      // %s" % fn.doc)
        print()

    ecartes = len(introspector.report.filtered)
    print("%d structure(s), %d variable(s) globale(s), %d fonction(s) depuis %d header(s)%s."
          % (len(structs), len(introspector.variables), len(introspector.functions),
             len(introspector.report.parsed),
             ", %d type(s) ecarte(s) par le filtre" % ecartes if ecartes else ""))
    _print_report(introspector, args.verbose)
    return _exit_code(introspector)


def cmd_gen(args, cfg):
    from scry.codegen import generator as codegen
    introspector = _introspector(args, cfg)
    structs = introspector.parse(args.header)
    path = codegen.generate(structs, cfg, header=args.header)
    print("Ecrit : %s  (%d structures)" % (path, len(structs)))
    print("Ecrit : %s" % os.path.join(str(cfg.output_dir), cfg.read_header))
    if cfg.emit_abi_checks:
        print("Ecrit : %s" % os.path.join(str(cfg.output_dir), cfg.abi_header))
    if args.pybind:
        from scry.codegen import pybind
        for written in pybind.generate(structs, cfg, header=args.header,
                                       variables=introspector.variables,
                                       functions=introspector.functions,
                                       read_only=args.read_only):
            if not written.endswith(cfg.abi_header):
                print("Ecrit : %s" % written)
    _print_report(introspector, args.verbose)
    return _exit_code(introspector)


#  Extensions de sources C++ : 'scry json x.hpp' veut presque toujours dire '-H x.hpp'.
_CXX_EXTENSIONS = (".h", ".hh", ".hpp", ".hxx", ".h++", ".inl", ".ipp", ".tpp",
                   ".c", ".cc", ".cpp", ".cxx", ".c++")


def _json_target_error(path):
    """Pourquoi 'scry json' ne doit pas ecrire dans ce fichier, ou None.

    L'argument est la sortie, pas l'entree : sans ce garde-fou, donner un header
    le remplacait par du JSON. Un export precedent, lui, se remplace.
    """
    if path.lower().endswith(_CXX_EXTENSIONS):
        return "%s est une source C++, pas un fichier de sortie" % path
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            head = fh.read(4096)
        if head.startswith(b"\xef\xbb\xbf"):
            head = head[3:]
        head = head.lstrip()
        if head and head[:1] not in (b"{", b"["):
            return "%s existe et n'est pas du JSON : il n'est pas remplace" % path
    return None


def cmd_json(args, cfg):
    from scry.codegen import generator as codegen
    refus = _json_target_error(args.out)
    if refus:
        print("[erreur] %s." % refus, file=sys.stderr)
        print("L'argument de 'scry json' est le fichier ecrit. Pour exporter ce header : "
              "scry json modele.json -H %s" % args.out, file=sys.stderr)
        return 1
    introspector = _introspector(args, cfg)
    structs = introspector.parse(args.header)
    print("Ecrit : %s" % codegen.dump_json(structs, args.out, cfg,
                                            headers=introspector.report.parsed))
    _print_report(introspector, args.verbose)
    return _exit_code(introspector)


def cmd_diff(args, cfg):
    """Compare un modele de reference au modele courant, ou a un second export.

    Code de retour 1 si un layout a change d'une facon qui fait lire a cote un
    lecteur par offset de l'ancienne version, ou si un header courant n'a pas pu
    etre lu : fait pour une CI.
    """
    from scry import diff
    ref = diff.load(args.ref)
    if args.new:
        new = diff.load(args.new)
        introspector = None
    else:
        introspector = _introspector(args, cfg)
        structs = introspector.parse(args.header)
        new = diff.document(structs, cfg, introspector.report.parsed)

    result = diff.compare(ref, new)
    failures = introspector.report.failures if introspector is not None else []
    for line in diff.report(result, partial=bool(failures)):
        print(line)
    if failures:
        print("Comparaison incomplete : %d header(s) en echec, voir [echec]." % len(failures))
    if introspector is not None:
        _print_report(introspector, args.verbose)
        if _exit_code(introspector):
            return 1
    if result.breaking:
        return 1
    return 1 if args.strict and not result.empty else 0


def cmd_raven(args, cfg):
    from scry.codegen import raven
    introspector = _introspector(args, cfg)
    structs = introspector.parse(args.header)
    names = args.channel or cfg.get_list("raven", "channels")
    types = args.struct or cfg.get_list("raven", "structs")
    out_dir = args.out or str(cfg.output_dir)
    name = args.name or cfg.get("raven", "name", "") or "raven"
    headers = [os.path.abspath(h).replace(os.sep, "/")
               for h in introspector.report.parsed]
    endian = args.endian or cfg.get("raven", "endian", "") or "little"
    for written in raven.generate(introspector.variables, names, out_dir, name, headers,
                                  structs=structs, type_names=types, endian=endian,
                                  char_unsigned=cfg.char_unsigned):
        print("Ecrit : %s" % written)
    _print_report(introspector, args.verbose)
    return _exit_code(introspector)


def cmd_producer(args, cfg):
    """Genere et compile le producteur de demonstration, et le lance au besoin."""
    from scry import producer
    introspector = _introspector(args, cfg)
    structs = introspector.parse(args.header)
    try:
        exe = producer.build(structs, cfg, header=args.header)
    except producer.ProducerError as exc:
        print("[erreur] %s" % exc, file=sys.stderr)
        return 1
    print("Producteur : %s  (%d structures)" % (exe, len(structs)))
    _print_report(introspector, args.verbose)
    if not args.run:
        print("Lancer : %s [--struct NOM] [--name %s]"
              % (exe, producer.segment_name(cfg)))
        return 0
    import subprocess
    cmd = [str(exe), "--name", args.name or producer.segment_name(cfg)]
    if args.struct:
        cmd += ["--struct", args.struct]
    try:
        return subprocess.call(cmd)
    except KeyboardInterrupt:
        return 0


def cmd_watch(args, cfg):
    """Affiche en continu les valeurs publiees dans un canal Scry."""
    import time

    from scry import producer
    from scry.runtime import shm, watch
    introspector = _introspector(args, cfg)
    structs = introspector.parse(args.header)
    name = args.name or producer.segment_name(cfg)
    try:
        source = shm.ShmChannelSource(name)
    except shm.ShmError as exc:
        print("[erreur] %s" % exc, file=sys.stderr)
        return 1
    try:
        struct = watch.pick_struct(structs, source, args.struct)
        while True:
            if not source.refresh() and source.stale:
                print("[erreur] le producteur a redemarre avec une autre structure : "
                      "relancer scry watch", file=sys.stderr)
                return 1
            lines = watch.render(struct, source, name)
            if not args.once:
                sys.stdout.write("\x1b[H\x1b[2J")
            print("\n".join(lines))
            sys.stdout.flush()
            if args.once:
                return 0
            time.sleep(args.interval)
    except watch.WatchError as exc:
        print("[erreur] %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        source.close()


def cmd_verify(args, cfg):
    """Compile les assertions ABI avec cl, g++ ou clang++, pour chaque profil."""
    from scry import verify

    profiles = verify.load_profiles(cfg)
    if args.profile:
        wanted = set(args.profile)
        profiles = [p for p in profiles if p[0] in wanted]
        if not profiles:
            print("[erreur] aucun profil nomme %s dans [verify] profiles."
                  % ", ".join(sorted(wanted)), file=sys.stderr)
            return 1

    introspector = _introspector(args, cfg)
    structs = introspector.parse(args.header)
    abi_path, results = verify.run(structs, cfg, profiles, header=args.header)

    if verify.is_msvc(cfg):
        print("Modele castxml : cl_flags = %s" % (cfg.cl_flags or "aucune, build release"))
    else:
        print("Modele castxml : %s, compile avec %s" % (cfg.compiler, verify.compiler_label(cfg)))
    print("Header ABI     : %s  (%d structures)" % (abi_path, len(structs)))
    print()
    for r in results:
        print("[%-5s] %-10s %s" % ("OK" if r.ok else "ECHEC", r.name, r.flags))
        shown = r.errors if args.verbose else r.errors[:10]
        for line in shown:
            print("          %s" % line)
        if len(shown) < len(r.errors):
            print("          ... %d autre(s), -v pour tout voir"
                  % (len(r.errors) - len(shown)))
        if not r.ok and not r.errors:
            print(r.output)

    _print_report(introspector, args.verbose)
    failed = [r.name for r in results if not r.ok]
    if failed:
        print()
        print("Le modele ne correspond pas aux profils : %s. Regler [castxml] "
              "%s et defines sur la configuration visee."
              % (", ".join(failed), "cl_flags" if verify.is_msvc(cfg) else "extra_cflags"))
    return 1 if failed else _exit_code(introspector)


def cmd_audit(args, cfg):
    """Tous les headers d'un projet, confrontes au compilateur, avec la raison de chaque echec."""
    from scry import audit

    try:
        headers = audit.find_headers(args.paths, args.skip or [])
    except ValueError as exc:
        print("[erreur] %s" % exc, file=sys.stderr)
        return 1
    if not headers:
        print("[erreur] aucun header sous %s" % ", ".join(args.paths), file=sys.stderr)
        return 1
    from scry import verify
    flags = audit.model_flags(cfg)
    print("%d headers, compiles avec %s %s, en %s"
          % (len(headers), verify.compiler_label(cfg), flags, args.std or cfg.std))
    done = []

    def progress(result):
        done.append(result)
        print("  %d/%d" % (len(done), len(headers)), end="\r", file=sys.stderr, flush=True)

    results = audit.run(headers, cfg, args.include or [], args.std or "", args.jobs,
                        progress if sys.stderr.isatty() else None)
    for line in audit.report(results, args.verbose):
        print(line)
    return 1 if any(r.state in audit.FAILURES for r in results) else 0


def cmd_viewer(args, cfg):
    """Compile le visualiseur C++ natif a partir du header genere."""
    if cfg.compiler != "msvc":
        print("[erreur] scry viewer ne sait compiler qu'avec MSVC (compiler = %s)."
              % cfg.compiler, file=sys.stderr)
        return 1
    from scry.viewer import build as viewer_build

    introspector = _introspector(args, cfg)
    structs = introspector.parse(args.header)
    try:
        exe = viewer_build.build(structs, cfg, header=args.header, fetch=args.fetch_imgui)
    except viewer_build.ViewerError as exc:
        print("[erreur] %s" % exc, file=sys.stderr)
        return 1
    print("Visualiseur : %s  (%d structures)" % (exe, len(structs)))
    _print_report(introspector, args.verbose)
    if args.run:
        viewer_build.launch(exe)
        print("Lance.")
    return 0


def cmd_ui(args, cfg):
    """Le visualiseur ImGui.

    L'import est local : sans lui, une machine sans OpenGL ne pourrait plus
    lancer 'scry check', ce qui est justement le diagnostic dont elle a besoin.
    """
    if sys.version_info < (3, 11):
        print("[erreur] scry ui demande Python 3.11 ou plus (imgui-bundle), et ce venv est en "
              "%d.%d. Les autres commandes marchent des Python 3.9 ; scry viewer --run compile "
              "un visualiseur C++ equivalent." % tuple(sys.version_info[:2]), file=sys.stderr)
        return 1
    try:
        from scry.ui import app
    except ImportError as exc:
        print("[erreur] interface graphique indisponible : %s" % exc, file=sys.stderr)
        print('Installer les dependances UI : pip install -e ".[ui]"', file=sys.stderr)
        return 1
    app.main(cfg=cfg, header=args.header, include_types=args.type,
             exclude_types=args.exclude_type)
    return 0


def main(argv=None):
    # Les options communes sont declarees dans un parent partage par le parseur
    # principal et par chaque sous-commande, pour que 'scry -H x dump' et
    # 'scry dump -H x' marchent tous les deux. SUPPRESS est indispensable :
    # sans lui, la sous-commande ecraserait avec None la valeur donnee avant.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-H", "--header", action="append",
                        default=argparse.SUPPRESS, metavar="CHEMIN",
                        help="header a parser, cumulable, motifs glob acceptes")
    common.add_argument("-c", "--config", default=argparse.SUPPRESS,
                        help="fichier ini alternatif")
    common.add_argument("-v", "--verbose", action="store_true",
                        default=argparse.SUPPRESS,
                        help="details : origine des types, doublons")
    common.add_argument("-t", "--type", action="append", metavar="MOTIF",
                        default=argparse.SUPPRESS,
                        help="ne garder que ces types : motifs glob sur le nom qualifie "
                             "('app::*'), cumulable ; sinon [introspection] include_types")
    common.add_argument("-x", "--exclude-type", action="append", metavar="MOTIF",
                        default=argparse.SUPPRESS,
                        help="ecarter ces types, cumulable ; l'emporte sur -t ; "
                             "sinon [introspection] exclude_types")
    common.add_argument("--traceback", action="store_true",
                        default=argparse.SUPPRESS,
                        help="pile complete en cas d'erreur")

    ap = argparse.ArgumentParser(description=__doc__, parents=[common],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("check", parents=[common],
                   help="verifie la configuration et l'outillage")
    p_cache = sub.add_parser("cache", parents=[common], help="le cache de parsing")
    p_cache.add_argument("--clear", action="store_true", help="vide le cache")
    sub.add_parser("dump", parents=[common], help="affiche l'arbre des structures")
    p_gen = sub.add_parser("gen", parents=[common], help="genere le header C++")
    p_gen.add_argument("--pybind", action="store_true",
                       help="genere aussi les bindings pybind11, le stub .pyi et le "
                            "fragment CMake")
    p_gen.add_argument("--read-only", action="store_true",
                       help="bindings sans aucun setter : pour un script qui observe "
                            "sans agir (sinon [pybind] read_only, ou writable pour "
                            "une liste blanche)")
    p_json = sub.add_parser("json", parents=[common], help="exporte le modele en JSON")
    p_json.add_argument("out", nargs="?", default="modele.json",
                        help="fichier JSON ecrit (defaut : modele.json) ; le header se "
                             "donne avec -H")
    p_diff = sub.add_parser("diff", parents=[common],
                            help="compare au modele de reference (scry json), code 1 si "
                                 "un layout a change")
    p_diff.add_argument("ref", help="export de reference, produit par scry json")
    p_diff.add_argument("new", nargs="?",
                        help="second export ; a defaut, les headers courants sont parses")
    p_diff.add_argument("--strict", action="store_true",
                        help="code 1 aussi pour un simple ajout (structure ou membre)")
    sub.add_parser("ui", parents=[common], help="visualiseur ImGui")
    p_raven = sub.add_parser("raven", parents=[common],
                             help="genere le descripteur .rvndesc et la glue de publication RAVEN")
    p_raven.add_argument("--channel", action="append", metavar="VARIABLE",
                         help="variable globale publiee comme canal, cumulable "
                              "(defaut : [raven] channels, sinon toutes)")
    p_raven.add_argument("--struct", action="append", metavar="STRUCT",
                         help="structure publiee comme canal (mode reseau : un message = "
                              "une struct), cumulable (defaut : [raven] structs)")
    p_raven.add_argument("--name", help="nom du descripteur (defaut : [raven] name)")
    p_raven.add_argument("--endian", choices=("little", "big"),
                         help="ordre des octets des nombres dans le flux (defaut : [raven] endian, "
                              "sinon little : PC x86 ou ARM) ; big pour un emetteur gros-boutiste "
                              "ou un protocole en ordre reseau")
    p_raven.add_argument("-o", "--out", help="dossier de sortie (defaut : [paths] output)")
    p_prod = sub.add_parser("producer", parents=[common],
                            help="compile le producteur de demonstration en memoire partagee")
    p_prod.add_argument("--run", action="store_true", help="le lance apres compilation")
    p_prod.add_argument("--struct", metavar="NOM", help="structure publiee, la premiere a defaut")
    p_prod.add_argument("--name", metavar="SEGMENT", help="nom du segment, [shm] name a defaut")
    p_watch = sub.add_parser("watch", parents=[common],
                             help="affiche en continu un canal de memoire partagee")
    p_watch.add_argument("--name", metavar="SEGMENT", help="nom du segment, [shm] name a defaut")
    p_watch.add_argument("--struct", metavar="NOM",
                         help="structure a decoder ; a defaut, celle annoncee par le segment")
    p_watch.add_argument("--once", action="store_true", help="un seul instantane, puis quitte")
    p_watch.add_argument("--interval", type=float, default=0.5, metavar="S",
                         help="periode de rafraichissement en secondes")
    p_verify = sub.add_parser("verify", parents=[common],
                              help="compile les assertions ABI (cl, g++, clang++), par profil")
    p_verify.add_argument("-p", "--profile", action="append", metavar="NOM",
                          help="ne verifier que ce profil, cumulable")
    p_audit = sub.add_parser("audit", parents=[common],
                             help="confronte tous les headers d'un projet au compilateur")
    p_audit.add_argument("paths", nargs="+", metavar="DOSSIER", help="dossiers ou headers")
    p_audit.add_argument("-I", "--include", action="append", metavar="DOSSIER",
                         help="dossier d'include en plus de [castxml] include_paths, cumulable")
    p_audit.add_argument("--std", metavar="STD", help="standard C++ (c++20) ; sinon [castxml] std")
    p_audit.add_argument("--skip", action="append", metavar="MOTIF",
                         help="ne pas auditer ces headers ('tests/*'), cumulable")
    p_audit.add_argument("-j", "--jobs", type=int, default=0, metavar="N",
                         help="headers en parallele ; 8 au plus par defaut")
    p_viewer = sub.add_parser("viewer", parents=[common],
                              help="compile le visualiseur C++ natif (ImGui, DirectX 11)")
    p_viewer.add_argument("--run", action="store_true",
                          help="lance l'executable apres compilation")
    p_viewer.add_argument("--fetch-imgui", action="store_true",
                          help="git clone de Dear ImGui s'il est absent ; sinon, "
                               "deposer les sources a la main (third_party/README.md)")

    args = ap.parse_args(argv)
    args.header = getattr(args, "header", None)
    args.config = getattr(args, "config", None)
    args.type = getattr(args, "type", None)
    args.exclude_type = getattr(args, "exclude_type", None)
    args.verbose = getattr(args, "verbose", False)
    args.traceback = getattr(args, "traceback", False)
    try:
        cfg = load_config(args.config) if args.config else load_config()
    except (OSError, configparser.Error) as exc:
        # -c vers un fichier absent, SCRY_CONFIG errone, ini mal forme : un message,
        # pas une pile.
        print("[configuration] %s" % exc, file=sys.stderr)
        return 1

    handlers = {"check": cmd_check, "dump": cmd_dump, "gen": cmd_gen,
                "json": cmd_json, "diff": cmd_diff, "ui": cmd_ui, "verify": cmd_verify,
                "producer": cmd_producer, "watch": cmd_watch, "raven": cmd_raven,
                "viewer": cmd_viewer, "audit": cmd_audit, "cache": cmd_cache}
    handler = handlers.get(args.cmd)
    if handler is None:
        ap.print_help()
        return 1

    try:
        return handler(args, cfg)
    except Exception as exc:
        if args.traceback:
            import traceback
            traceback.print_exc()
        else:
            # Le type compte autant que le message : une KeyError n'affiche que
            # sa cle, ce qui ne dit rien de son origine sans le nom de classe.
            print("[%s] %s" % (type(exc).__name__, exc), file=sys.stderr)
            print("Relancer avec --traceback pour la pile complete.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
