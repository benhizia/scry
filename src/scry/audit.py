"""scry audit : tous les headers d'un projet, confrontes au compilateur en une commande.

Pour chaque header, seul dans son propre processus : castxml le lit, Scry ecrit ses
assertions, et le vrai compilateur les compile (scry.verify). Un header a un et un seul
de ces etats :

  confirme        les assertions compilent : Scry et le compilateur sont d'accord ;
  refuse          une assertion echoue : le modele ne decrit pas ce que fait le compilateur
                  avec ces options ;
  non compilable  castxml l'a lu, mais le compilateur refuse le header lui-meme ;
  sans structure  lu, mais il ne definit rien a verifier ;
  pas lu          castxml n'a pas pu le compiler, et on dit pourquoi.

Un include introuvable est cherche parmi les fichiers des dossiers audites. S'il n'y a
qu'un candidat, son dossier est ajoute et le header relu ; le compte rendu donne ces
dossiers, a reporter dans [castxml] include_paths.
"""

import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from scry import verify
from scry.config import Config, load_config, split_flags
from scry.parsing import msvc_env

CONFIRME, REFUSE, NON_COMPILABLE = "confirme", "refuse", "non compilable"
SANS_STRUCTURE, PAS_LU = "sans structure", "pas lu"
ORDER = [REFUSE, NON_COMPILABLE, PAS_LU, SANS_STRUCTURE, CONFIRME]
FAILURES = (REFUSE, NON_COMPILABLE, PAS_LU)

EXTENSIONS = (".h", ".hh", ".hpp", ".hxx")
SKIPPED_DIRS = ("third_party", "build", "generated", "node_modules")
TIMEOUT = 300
MAX_SEARCHES = 40          # includes retrouves pour un header, au plus
_MARK = "@scry-audit "
_MISSING = re.compile(r"fatal error: '([^']+)' file not found")
_CASTXML_ERROR = re.compile(r"^(.*?):(\d+):\d+: (?:fatal )?error: (.*)$", re.M)


class Result(object):
    def __init__(self, header: Path, state: str, reason: str = "", structs: int = 0,
                 asserts: int = 0, includes: Sequence[str] = ()):
        self.header = header
        self.state = state
        self.reason = reason
        self.structs = structs
        self.asserts = asserts
        self.includes = list(includes)      # dossiers trouves en route


def find_headers(paths: Sequence[str], skip: Sequence[str] = ()) -> List[Path]:
    """Headers des dossiers donnes, sans les dependances ni les dossiers caches."""
    out = []
    for raw in paths:
        root = Path(raw).resolve()
        if root.is_file():
            out.append(root)
            continue
        if not root.is_dir():
            raise ValueError("introuvable : %s" % raw)
        for folder, dirs, names in os.walk(str(root)):
            dirs[:] = sorted(d for d in dirs
                             if d.lower() not in SKIPPED_DIRS and not d.startswith("."))
            for name in sorted(names):
                path = Path(folder) / name
                relative = path.relative_to(root).as_posix()
                if name.lower().endswith(EXTENSIONS) and not any(
                        fnmatch.fnmatch(relative, motif) for motif in skip):
                    out.append(path)
    return list(dict.fromkeys(out))


def include_dir(wanted: str, headers: Sequence[Path]) -> Optional[str]:
    """Le dossier a donner en -I pour que 'wanted' se trouve, s'il n'y en a qu'un."""
    parts = Path(wanted).parts
    found = {str(Path(*h.parts[:-len(parts)])) for h in headers
             if h.parts[-len(parts):] == parts}
    return found.pop() if len(found) == 1 else None


def model_flags(cfg: Config) -> str:
    """Les options de build que le modele decrit, celles que castxml a vues : le modele
    ne pretend rien des autres configurations, que 'scry verify' compare."""
    if verify.is_msvc(cfg):
        return cfg.cl_flags or "/MD"
    return " ".join(f for f in split_flags(cfg.extra_cflags, msvc=False)
                    if f.startswith(("-D", "-U", "-m", "-f")))


# -- dans le processus d'un header ---------------------------------------------
def _check(header: str, cfg: Config) -> Dict:
    from scry.parsing.introspect import Introspector

    structs = Introspector(cfg).parse([header])
    if not structs:
        return {"state": SANS_STRUCTURE}
    abi, results = verify.run(structs, cfg, [("modele", model_flags(cfg))], header=[header])
    asserts = Path(abi).read_text(encoding="utf-8").count("static_assert(")
    out = {"structs": len(structs), "asserts": asserts}
    if results[0].ok:
        return dict(out, state=CONFIRME)
    errors = results[0].errors or [results[0].output.strip()[-300:] or "sans message"]
    ours = [e for e in errors if e.startswith("Scry : ")]
    return dict(out, state=REFUSE if ours else NON_COMPILABLE, reason=(ours or errors)[0])


def _worker(argv: Sequence[str]) -> int:
    header, config = argv
    cfg = load_config(config) if config else load_config()
    print(_MARK + json.dumps(_check(header, cfg)))
    return 0


# -- dans le processus de la commande --------------------------------------------
def _launch(header: Path, cfg: Config, includes: Sequence[str], std: str
            ) -> Tuple[Optional[Dict], str]:
    """Un header dans un processus a part : castxml ecrit ses erreurs sur stderr, et un
    header qui le fait planter n'emporte pas les autres."""
    with tempfile.TemporaryDirectory(prefix="scry_audit_") as tmp:
        env = dict(os.environ, SCRY_PATHS_OUTPUT=tmp, SCRY_PATHS_CACHE="off",
                   SCRY_CASTXML_STD=std, SCRY_CASTXML_INCLUDE_PATHS=";".join(includes),
                   PYTHONIOENCODING="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "scry.audit", str(header), str(cfg.source or "")],
                env=env, timeout=TIMEOUT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            return None, "delai depasse (%d s)" % TIMEOUT
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith(_MARK):
            return json.loads(line[len(_MARK):]), proc.stdout
    return None, proc.stdout


def _why(output: str) -> str:
    """La premiere erreur de castxml, sinon la derniere ligne."""
    missing = _MISSING.search(output)
    if missing:
        return "include introuvable : %s" % missing.group(1)
    error = _CASTXML_ERROR.search(output)
    if error and "/VC/Tools/MSVC/" in error.group(1).replace("\\", "/"):
        return "castxml ne sait pas lire la STL de Visual Studio, le header n'y est pour rien : " \
               "%s:%s : %s" % (Path(error.group(1)).name, error.group(2), error.group(3).strip())
    if error:
        return "%s:%s : %s" % (Path(error.group(1)).name, error.group(2), error.group(3).strip())
    lines = [ligne.strip() for ligne in output.splitlines() if ligne.strip()]
    return lines[-1] if lines else "sans message"


def check_header(header: Path, cfg: Config, known: Sequence[Path],
                 includes: Sequence[str] = (), std: str = "") -> Result:
    """Etat d'un header. known : les fichiers ou chercher un include manquant."""
    std = std or cfg.std
    base = list(cfg.include_paths) + [os.path.abspath(d) for d in includes]
    added = []  # type: List[str]
    for _ in range(MAX_SEARCHES):
        answer, output = _launch(header, cfg, base + added, std)
        if answer is not None:
            return Result(header, answer["state"], answer.get("reason", ""),
                          answer.get("structs", 0), answer.get("asserts", 0), added)
        missing = _MISSING.search(output)
        folder = include_dir(missing.group(1), known) if missing else None
        if folder is None or folder in base + added:
            break
        added.append(folder)
    reason = _why(output)
    # Rien ne manque, mais le C++ est refuse : le header demande-t-il un standard plus recent ?
    if not missing and re.search(r"(11|14|17)$", std):
        answer, _ = _launch(header, cfg, base + added, "c++20")
        if answer is not None:
            reason = "demande C++20 (--std c++20) ; en %s, %s" % (std, reason)
    return Result(header, PAS_LU, reason, includes=added)


def run(headers: Sequence[Path], cfg: Config, includes: Sequence[str] = (), std: str = "",
        jobs: int = 0, progress=None) -> List[Result]:
    jobs = jobs or min(8, os.cpu_count() or 1)
    if verify.is_msvc(cfg):
        msvc_env.prepare_cl(cfg)        # vcvars une seule fois : les processus en heritent

    def one(header):
        result = check_header(header, cfg, headers, includes, std)
        if progress is not None:
            progress(result)
        return result

    with ThreadPoolExecutor(jobs) as pool:
        return list(pool.map(one, headers))


def _relative(path: Path) -> str:
    try:
        return path.relative_to(Path.cwd()).as_posix()
    except ValueError:
        return str(path)


def report(results: Sequence[Result], verbose: bool = False) -> List[str]:
    """Le compte rendu : le total, puis les headers a regarder et leur raison."""
    lines = []
    for state in ORDER:
        found = [r for r in results if r.state == state]
        if not found:
            continue
        total = sum(r.asserts for r in found)
        lines.append("%4d  %s%s" % (len(found), state,
                                    " (%d assertions)" % total if state == CONFIRME else ""))
    for state in ORDER:
        found = [r for r in results if r.state == state]
        if not found or not (verbose or state in FAILURES):
            continue
        lines += ["", state.capitalize()]
        for r in found:
            lines.append("  %s%s" % (_relative(r.header), " : %s" % r.reason if r.reason else ""))
    folders = sorted({d for r in results for d in r.includes})
    if folders:
        lines += ["", "Dossiers d'include trouves en route, a reporter dans [castxml] "
                  "include_paths :"]
        lines += ["  %s" % d for d in folders]
    return lines


if __name__ == "__main__":
    sys.exit(_worker(sys.argv[1:]))
