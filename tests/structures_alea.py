"""Structures C++ au hasard, comparees au compilateur.

On tire des types au hasard (champs de bits, unions, bases, tableaux, packing, alignas...),
Scry les lit dans un header, et un programme C++ dit la verite. Pas en refaisant le calcul :
par l'experience. Pour chaque donnee, il ecrit une valeur dans une memoire toute a zero, puis
dans une memoire toute a un. Les bits egaux dans les deux cas sont ceux de la donnee, et eux
seuls : cela marche la ou offsetof est interdit (champs de bits), et a travers les unions, les
classes de base et les tableaux.

Compare ensuite, pour chaque type :
  - sizeof et alignof ;
  - les bits de chaque donnee decrite par le .rvndesc (ce que lit Vigie) ;
  - la valeur relue par le .rvndesc et par scry.runtime.memory (ce qu'affiche l'IHM) ;
  - aucune donnee oubliee, aucune en trop.

    python tests/structures_alea.py                     20 lots de 60 types
    python tests/structures_alea.py --lots 200 --graine 5000
    python tests/structures_alea.py --graine 5003 --type T17   montre ce type et ses ecarts
    python tests/structures_alea.py --wsl Debian        depuis Windows, l'ABI de Linux : castxml
                                                        vise x86_64-linux-gnu, et le g++ de la
                                                        WSL dit la verite

Un lot = une graine : meme graine, memes types, sur tous les postes.
"""

import argparse
import concurrent.futures
import os
import random
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import toolchain  # noqa: E402
from scry import model  # noqa: E402
from scry.codegen import raven  # noqa: E402
from scry.config import load_config  # noqa: E402
from scry.parsing.introspect import Introspector  # noqa: E402
from scry.runtime import memory  # noqa: E402

TYPES_PAR_LOT = 60
DONNEES_MAX = 70  # par type : au-dela, on n'ajoute plus de membre
ENTIERS = [
    "signed char",
    "unsigned char",
    "short",
    "unsigned short",
    "int",
    "unsigned int",
    "long",
    "unsigned long",
    "long long",
    "unsigned long long",
    "int8_t",
    "uint8_t",
    "int16_t",
    "uint16_t",
    "int32_t",
    "uint32_t",
    "int64_t",
    "uint64_t",
    "size_t",
]
# Ce que <cstdint> et <cstddef> donnent sous Linux x86-64.
STDINT_LINUX = """#if defined(SCRY_VRAI)
#include <cstdint>
#include <cstddef>
#else
typedef signed char int8_t; typedef unsigned char uint8_t; typedef short int16_t;
typedef unsigned short uint16_t; typedef int int32_t; typedef unsigned int uint32_t;
typedef long int64_t; typedef unsigned long uint64_t; typedef unsigned long size_t;
#endif"""
CARACTERES = ["char", "wchar_t", "char16_t", "char32_t"]
SCALAIRES = ENTIERS + CARACTERES + ["bool", "float", "double", "bool", "float", "double"]


class Donnee(object):
    """Une feuille : comment l'ecrire en C++, et ou le .rvndesc doit la decrire."""

    def __init__(self, cxx, chemin, ctype, nature, indice=0, bits=None, valeurs=(), const=False):
        self.cxx = cxx  # "a.b[2].c", a la suite de "o."
        self.chemin = chemin  # chemin du .rvndesc, sans l'indice d'un tableau de scalaires
        self.ctype = ctype
        self.nature = nature  # entier, reel, enum, pointeur, bloc
        self.indice = indice  # element, tableau mis a plat
        self.bits = bits
        self.valeurs = valeurs  # enum : les valeurs declarees
        self.const = const  # ecrit malgre son const : le header ne change pas
        self.base = ctype  # le type derriere les alias (Tirage.lot)

    def sous(self, cxx, chemin=None):
        """La meme, vue depuis un type englobant."""
        return Donnee(
            cxx + self.cxx,
            (cxx if chemin is None else chemin) + self.chemin,
            self.ctype,
            self.nature,
            self.indice,
            self.bits,
            self.valeurs,
            self.const,
        )


class Type(object):
    def __init__(self, nom, genre, texte, donnees, ancetres, virtuel=False):
        self.nom, self.genre, self.texte = nom, genre, texte
        self.donnees = donnees  # type: List[Donnee]
        self.ancetres = ancetres  # lui-meme et ses bases, de tous niveaux
        self.virtuel = virtuel  # a une base virtuelle, directe ou non
        # Le plus grand alignas a l'interieur : en demander un plus petit est une erreur.
        self.aligne = 16
        self.construit = False  # a un constructeur (virtuel, atomic) : interdit dans un anonyme


class Tirage(object):
    """Un lot de types. Tout vient de la graine."""

    def __init__(self, graine, wsl=""):
        self.r = random.Random(graine)
        self.wsl = wsl  # distribution, ou "" : le compilateur du poste
        self.n = 0
        self.types = []  # type: List[Type]
        self.enums = []  # (nom, valeurs, type sous-jacent ou "")
        self.alias = []  # (nom, type vise, nature, valeurs, dimension, const ou volatile)
        self.prologue = []

    def nom(self, p="m"):
        self.n += 1
        return "%s%d" % (p, self.n)

    def lot(self, combien=TYPES_PAR_LOT):
        for _ in range(8):
            self._enum()
        for _ in range(12):
            self._alias()
        for i in range(combien):
            self.types.append(self._type("T%d" % i))
        for t in self.types:
            for d in t.donnees:
                d.base = self._base(d.ctype)
        return self

    def header(self):
        lignes = (
            [
                "#pragma once",
                "#include <cstddef>",
                "#include <cstdint>",
                "#include <array>",
                "#include <atomic>",
                "namespace alea {",
            ]
            if not self.wsl
            else ["#pragma once", STDINT_LINUX, "namespace alea {"]
        )
        lignes += [
            "template <typename T, int N> struct Boite { T un; T table[N]; unsigned char fin; };"
        ]
        return "\n".join(lignes + self.prologue + [t.texte for t in self.types] + ["}", ""])

    # -- briques ------------------------------------------------------------
    def _enum(self):
        r = self.r
        nom = self.nom("E")
        sous = r.choice(
            [
                "",
                "",
                "unsigned char",
                "signed char",
                "short",
                "unsigned short",
                "int",
                "unsigned int",
                "long long",
            ]
        )
        signe = sous in ("signed char", "short", "int", "long long") or (
            not sous and r.random() < 0.4
        )
        haut = {
            "unsigned char": 255,
            "signed char": 127,
            "short": 32767,
            "unsigned short": 65535,
        }.get(sous, 2**31 - 1)
        bas = -haut - 1 if signe else 0
        valeurs = sorted(
            set(
                [0, 1]
                + [
                    r.choice([r.randint(max(bas, -4), 7), r.randint(bas, haut), haut])
                    for _ in range(r.randint(0, 5))
                ]
            )
        )
        classe = r.random() < 0.5
        self.prologue.append(
            "enum %s%s%s { %s };"
            % (
                "class " if classe else "",
                nom,
                " : " + sous if sous else "",
                ", ".join(
                    "%s_%d = %s" % (nom, i, v if v != -(2**31) else "-2147483647 - 1")
                    for i, v in enumerate(valeurs)
                ),
            )
        )
        self.enums.append((nom, valeurs, sous))

    def _alias(self):
        """typedef ou using, d'un scalaire, d'une enum, d'un autre alias ou d'un tableau : le
        pain quotidien des headers de tiers."""
        r = self.r
        t, nature, valeurs = self._scalaire(alias=r.random() < 0.3)
        nom, dim = self.nom("Al"), r.choice([0, 0, 0, 0, r.randint(1, 4)])
        cv = r.choice(["", "", "", "const ", "volatile "]) if not dim else ""
        if nature == "pointeur":
            cv = ""
        if r.random() < 0.5:
            texte = "typedef %s%s %s%s;" % (cv, t, nom, "[%d]" % dim if dim else "")
        else:
            texte = "using %s = %s%s%s;" % (nom, cv, t, "[%d]" % dim if dim else "")
        self.prologue.append(texte)
        self.alias.append((nom, t, nature, valeurs, dim, bool(cv)))

    def _base(self, t):
        """Le type derriere les alias."""
        for nom, vise, _, _, _, _ in self.alias:
            if nom == t:
                return self._base(vise)
        return t

    def _scalaire(self, alias=True):
        """(type, nature, valeurs)"""
        x = self.r.random()
        choix = [a for a in self.alias if not a[4] and not a[5]]
        if alias and choix and self.r.random() < 0.25:
            nom, _, nature, valeurs, _, _ = self.r.choice(choix)
            return nom, nature, valeurs
        if x < 0.72:
            t = self.r.choice(SCALAIRES)
            return t, "reel" if t in ("float", "double") else "entier", ()
        if x < 0.88:
            nom, valeurs, _ = self.r.choice(self.enums)
            return nom, "enum", valeurs
        return self.r.choice(["void*", "const char*", "int**", "unsigned char*"]), "pointeur", ()

    def _membre(self, prof):
        """(lignes, donnees) d'un membre quelconque."""
        r = self.r
        x = r.random()
        if x < 0.34:
            return self._simple()
        if x < 0.56:
            return self._bits()
        if x < 0.70:
            return self._tableau()
        if x < 0.84 and self.types:
            return self._agregat()
        if x < 0.95 and prof < 3:
            return self._imbrique(prof)
        return self._particulier()

    def _simple(self):
        t, nature, valeurs = self._scalaire()
        m = self.nom()
        avant = ""
        if self.r.random() < 0.08:
            avant = "alignas(%d) " % self.r.choice([16, 32])
        if self.r.random() < 0.06:
            t += " volatile"
        return ["%s%s %s;" % (avant, t, m)], [
            Donnee(m, m, t.replace(" volatile", ""), nature, valeurs=valeurs)
        ]

    def _bits(self):
        r = self.r
        lignes, donnees = [], []
        for _ in range(r.randint(1, 5)):
            x = r.random()
            if x < 0.12:
                nom, valeurs, sous = r.choice(self.enums)
                large = {
                    "unsigned char": 8,
                    "signed char": 8,
                    "short": 16,
                    "unsigned short": 16,
                    "long long": 64,
                }.get(sous, 32)
                t, nature, w = nom, "enum", r.randint(min(3, large), large)
            elif x < 0.22:
                t, nature, w, valeurs = "bool", "entier", 1, ()
            else:
                t = r.choice(ENTIERS + ["char"])
                large = {
                    "char": 8,
                    "signed char": 8,
                    "unsigned char": 8,
                    "int8_t": 8,
                    "uint8_t": 8,
                    "short": 16,
                    "unsigned short": 16,
                    "int16_t": 16,
                    "uint16_t": 16,
                    "int64_t": 64,
                    "uint64_t": 64,
                    "size_t": 64,
                    "long long": 64,
                    "unsigned long long": 64,
                }
                w = r.randint(1, large.get(t, 32))  # long : 32 bits sous Windows
                if r.random() < 0.6:
                    w = min(w, r.randint(1, 7))
                nature, valeurs = "entier", ()
                # Le meme type, sous un autre nom.
                autres = [
                    a[0] for a in self.alias if self._base(a[0]) == t and not a[4] and not a[5]
                ]
                if autres and r.random() < 0.5:
                    t = r.choice(autres)
            y = r.random()
            if y < 0.06:
                lignes.append("%s : 0;" % t)
            elif y < 0.14:
                lignes.append("%s : %d;" % (t, w))
            else:
                m = self.nom("b")
                lignes.append("%s %s : %d;" % (t, m, w))
                donnees.append(Donnee(m, m, t, nature, bits=w, valeurs=valeurs))
        return lignes, donnees

    def _tableau(self):
        r = self.r
        t, nature, valeurs = self._scalaire()
        m = self.nom("a")
        dims = [r.randint(1, 5) for _ in range(r.choice([1, 1, 1, 2, 3]))]
        donnees, total = [], 1
        for d in dims:
            total *= d
        for plat in sorted(set([0, total - 1, r.randrange(total)])):
            reste, idx = plat, []
            for d in reversed(dims):
                idx.append(reste % d)
                reste //= d
            donnees.append(
                Donnee(
                    m + "".join("[%d]" % i for i in reversed(idx)),
                    m,
                    t,
                    nature,
                    plat,
                    valeurs=valeurs,
                )
            )
        return ["%s %s%s;" % (t, m, "".join("[%d]" % d for d in dims))], donnees

    def _agregat(self):
        r = self.r
        t = r.choice(self.types)
        m = self.nom("s")
        if r.random() < 0.7:
            return ["%s %s;" % (t.nom, m)], [d.sous(m + ".") for d in t.donnees]
        n = r.randint(1, 3)
        if r.random() < 0.15:
            # Plusieurs dimensions de structures : un bloc d'octets dans le .rvndesc, c'est voulu.
            return ["%s %s[%d][2];" % (t.nom, m, n)], []
        return (
            ["%s %s[%d];" % (t.nom, m, n)],
            [d.sous("%s[%d]." % (m, i)) for i in sorted({0, n - 1}) for d in t.donnees],
        )

    def _imbrique(self, prof):
        """struct ou union ecrite sur place, anonyme ou non."""
        r = self.r
        genre = r.choice(["struct", "union", "union"])
        lignes, donnees = [], []
        m = "" if r.random() < 0.5 else self.nom("u")
        for _ in range(r.randint(1, 4)):
            li, d = self._membre(prof + 1)
            # Un type anonyme ne contient que des donnees ; et un type sans nom, meme suivi d'un
            # membre, n'a pas de statique.
            if any(t.construit and re.search(r"\b%s\b" % t.nom, "\n".join(li)) for t in self.types):
                continue
            if not m and atomique("\n".join(li)):
                continue
            if re.search(r"^ *static" if m else r"^ *(static|typedef|int f_)", "\n".join(li), re.M):
                continue
            lignes += li
            donnees += d
        if not lignes:
            return self._simple()
        corps = ["%s {" % genre] + ["    " + x for x in lignes] + ["} %s;" % m if m else "};"]
        return corps, [d.sous(m + ".") if m else d for d in donnees]

    def _particulier(self):
        r = self.r
        m = self.nom("p")
        x = r.random()
        speciaux = [a for a in self.alias if a[4] or a[5]]
        if x < 0.3 and speciaux:
            # Alias d'un tableau, ou d'un type const ou volatile.
            nom, t, nature, valeurs, dim, cv = r.choice(speciaux)
            t = self._base(t)
            if dim:
                return ["%s %s;" % (nom, m)], [
                    Donnee("%s[%d]" % (m, i), m, t, nature, i, valeurs=valeurs)
                    for i in sorted({0, dim - 1})
                ]
            return ["%s %s;" % (nom, m)], [Donnee(m, m, t, nature, valeurs=valeurs, const=cv)]
        x = r.random()
        if x < 0.1:
            # Template instancie : son nom contient des virgules, et un membre depend de l'argument.
            t, nature, valeurs = self._scalaire()
            n = r.randint(1, 4)
            return ["Boite<%s, %d> %s;" % (t, n, m)], [
                Donnee(m + ".un", m + ".un", t, nature, valeurs=valeurs),
                Donnee(
                    "%s.table[%d]" % (m, n - 1), m + ".table", t, nature, n - 1, valeurs=valeurs
                ),
                Donnee(m + ".fin", m + ".fin", "unsigned char", "entier"),
            ]
        if x < 0.3:
            t, nature, valeurs = self._scalaire()
            n = r.randint(1, 5)
            if self.wsl:  # pas de STL de Linux sous Windows
                return self._simple()
            interne = "_Elems" if toolchain.IS_MSVC else "_M_elems"
            return ["std::array<%s, %d> %s;" % (t, n, m)], [
                Donnee(
                    "%s.%s[%d]" % (m, interne, i),
                    "%s.%s" % (m, interne),
                    t,
                    nature,
                    i,
                    valeurs=valeurs,
                )
                for i in sorted({0, n - 1})
            ]
        if x < 0.55 and not self.wsl:
            t = r.choice(ENTIERS + ["bool"])
            return ["std::atomic<%s> %s;" % (t, m)], [Donnee(m, m, t, "entier")]
        if x < 0.65:
            return ["static const int %s = 3;" % m], []
        if x < 0.75:
            return ["typedef int %s_t;" % m, "%s_t %s;" % (m, m)], [
                Donnee(m, m, m + "_t", "entier")
            ]
        if x < 0.85:
            return ["void (*%s)(int);" % m], [Donnee(m, m, "", "bloc")]
        if x < 0.92:
            return ["int f_%s() const { return 0; }" % m], []
        return ["long double %s;" % m], [Donnee(m, m, "long double", "bloc")]

    # -- types ----------------------------------------------------------------
    def _type(self, nom):
        r = self.r
        genre = r.choice(["struct", "struct", "struct", "struct", "class", "union"])
        lignes, donnees, bases = [], [], []
        virtuel, ancetres = False, {nom}
        if genre != "union" and r.random() < 0.3:
            choix = [t for t in self.types if t.genre != "union"]
            r.shuffle(choix)
            for b in choix[: r.choice([1, 1, 2, 3])]:
                # Deux fois le meme ancetre : ses membres seraient ambigus en C++ aussi.
                if len(donnees) + len(b.donnees) > DONNEES_MAX or ancetres & b.ancetres:
                    continue
                ancetres |= b.ancetres
                v = r.random() < 0.08
                virtuel = virtuel or v or b.virtuel
                bases.append("public %s%s" % ("virtual " if v else "", b.nom))
                # Une base virtuelle n'a pas de place fixe : Scry la signale sans la decrire.
                if not v:
                    donnees += [d.sous("") for d in b.donnees]
        vide = r.random() < 0.04 and genre != "union"
        for _ in range(0 if vide else r.randint(1, 9)):
            li, d = self._membre(0)
            if len(donnees) + len(d) > DONNEES_MAX:
                continue
            if genre == "class" and r.random() < 0.3:
                lignes.append(r.choice(["public:", "protected:", "private:"]))
            lignes += li
            donnees += d
        polymorphe = genre != "union" and not vide and r.random() < 0.1
        if polymorphe:
            lignes.insert(0, "virtual void v_%s() {}" % nom)
        if genre == "class":
            lignes.insert(0, "public:")
        aligne = max(
            [16]
            + [int(x) for x in re.findall(r"alignas\((\d+)\)", "\n".join(lignes))]
            + [
                t.aligne
                for t in self.types
                if re.search(r"\b%s\b" % t.nom, "\n".join(lignes + bases))
            ]
        )
        impose = r.choice([x for x in (16, 32, 64) if x >= aligne]) if r.random() < 0.08 else 0
        corps = "%s %s%s%s {\n%s\n};" % (
            genre,
            "alignas(%d) " % impose if impose else "",
            nom,
            " : " + ", ".join(bases) if bases else "",
            "\n".join("    " + x for x in lignes),
        )
        # Sous MSVC, un type a base virtuelle ou a alignas ne se serre pas toujours : c'est au
        # compilateur de dire ce qu'il en fait, Scry doit seulement etre d'accord.
        # gcc et clang ne serrent pas de meme un membre qui n'est pas un POD : Scry suit clang.
        # Sans agregat ni base, ils sont d'accord.
        gnu = self.wsl or toolchain.KIND == "gnu"
        if (
            gnu
            and genre != "union"
            and not bases
            and r.random() < 0.1
            and not any(re.search(r"\b%s\b" % t.nom, corps) for t in self.types)
        ):
            corps = corps.replace(genre, genre + " [[gnu::packed]]", 1)
        elif r.random() < 0.22:
            corps = "#pragma pack(push, %d)\n%s\n#pragma pack(pop)" % (
                r.choice([1, 2, 4, 8]),
                corps,
            )
        t = Type(nom, genre, corps, donnees, ancetres, virtuel)
        t.aligne = max(aligne, impose)
        t.construit = (
            polymorphe
            or virtuel
            or atomique(corps)
            or any(x.construit for x in self.types if re.search(r"\b%s\b" % x.nom, corps))
        )
        return t


def atomique(texte):
    """std::atomic a un constructeur : g++ le refuse dans un type anonyme, MSVC l'accepte."""
    return toolchain.KIND == "gnu" and "std::atomic" in texte


# -- le programme qui dit la verite -------------------------------------------
PROLOGUE = """
#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <type_traits>
// Les membres prives : g++ a -fno-access-control. Les rendre publics par macro changerait ce que
// l'on mesure, car l'ABI d'Itanium range autrement une classe qui a des membres prives.
#if defined(_MSC_VER)
#define private public
#define protected public
#endif
#include "alea.h"
#undef private
#undef protected
using namespace alea;
alignas(64) static unsigned char g[1 << 16];
static void dump(const char* q, size_t n) {
    std::fputs(q, stdout);
    for (size_t i = 0; i < n; ++i) std::printf("%02x", g[i]);
}
// La valeur relue par le compilateur : la seule verite, troncature et signe compris.
template <class V> static void dit(V v) {
    if constexpr (std::is_enum<V>::value)
        dit(static_cast<typename std::underlying_type<V>::type>(v));
    else if constexpr (std::is_floating_point<V>::value) std::printf(" %.17g", double(v));
    else if constexpr (std::is_pointer<V>::value)
        std::printf(" %llu", (unsigned long long)(uintptr_t)(v));
    else if constexpr (std::is_signed<V>::value) std::printf(" %lld", (long long)(v));
    else std::printf(" %llu", (unsigned long long)(v));
}
#define DEUX(T, i, ECRIT, LIT) { \\
    T& o = *reinterpret_cast<T*>(g); \\
    std::printf("D %s %d", #T, i); \\
    std::memset(g, 0, sizeof(T)); ECRIT; LIT; dump(" ", sizeof(T)); \\
    std::memset(g, 0xFF, sizeof(T)); ECRIT; LIT; dump(" ", sizeof(T)); std::puts(""); }
"""


def programme(tirage: Tirage) -> str:
    r = random.Random(tirage.r.random())
    out = [PROLOGUE]
    for t in tirage.types:
        out.append("static void essai_%s() {" % t.nom)
        out.append(
            '    std::printf("T %s %%zu %%zu\\n", sizeof(%s), alignof(%s));' % (t.nom, t.nom, t.nom)
        )
        # Au-dela, seules la taille et l'alignement sont compares (tableaux de tableaux de...).
        out.append("    if constexpr (sizeof(%s) <= 20000) {" % t.nom)
        for i, d in enumerate(t.donnees):
            if d.nature == "bloc":
                out.append(
                    "    DEUX(%s, %d, std::memset((void*)&o.%s, 0x5A, sizeof(o.%s)), "
                    'std::printf(" 0"))'
                    % (t.nom, i, d.cxx, d.cxx)
                )
                continue
            if d.nature == "reel":
                v = "%s(%d) / 8" % (d.ctype, r.randint(-100000, 100000))
            elif d.nature == "enum":
                # Souvent une valeur non declaree : un masque de drapeaux, un protocole plus recent.
                v = "static_cast<%s>(%s)" % (
                    d.ctype,
                    "%dLL" % r.choice(d.valeurs)
                    if r.random() < 0.5
                    else "(long long)(0x%xull)" % r.getrandbits(64),
                )
            elif d.nature == "pointeur":
                v = "reinterpret_cast<%s>(uintptr_t(0x%xull))" % (d.ctype, r.getrandbits(47))
            elif d.base == "bool":
                v = r.choice(["true", "false"])
            else:
                v = "static_cast<decltype(o.%s + 0)>(0x%xull)" % (
                    d.cxx,
                    r.choice([r.getrandbits(64), r.getrandbits(64), 2**64 - 1, r.getrandbits(8)]),
                )
                if ".store" not in d.cxx:
                    v = "(0x%xull)" % r.choice([r.getrandbits(64), 2**64 - 1, r.getrandbits(8)])
            ctype = (
                "alea::%s::%s" % (t.nom, d.ctype)
                if d.ctype.endswith("_t") and d.ctype[0] == "p"
                else d.ctype
            )
            if ctype.startswith("alea::"):
                ctype = "int"
            cible = "*(%s*)&o.%s" % (d.ctype, d.cxx) if d.const else "o." + d.cxx
            out.append(
                "    DEUX(%s, %d, %s = %s, dit<%s>(o.%s))"
                % (
                    t.nom,
                    i,
                    cible,
                    v if d.nature != "entier" or d.base == "bool" else "(%s)%s" % (ctype, v),
                    ctype,
                    d.cxx,
                )
            )
        out.append("    }\n}")
    out.append("int main() {")
    out += ["    essai_%s();" % t.nom for t in tirage.types]
    out.append("}")
    return "\n".join(out) + "\n"


# -- le .rvndesc, lu comme le fait Vigie (libs/flow/src/core/descriptor.cpp) ---
class Champ(object):
    def __init__(self, nature, offset, taille, nombre):
        self.nature, self.offset, self.taille, self.nombre = nature, offset, taille, nombre
        self.bit = None  # (decalage, largeur) dans l'unite

    def bits(self, i) -> range:
        debut = 8 * (self.offset + i * self.taille)
        if self.bit:
            return range(debut + self.bit[0], debut + self.bit[0] + self.bit[1])
        return range(debut, debut + 8 * self.taille)

    def valeur(self, octets, i):
        brut = octets[self.offset + i * self.taille :][: self.taille]
        if self.nature == "float":
            return (
                struct.unpack("<f" if self.taille == 4 else "<d", brut)[0]
                if self.taille in (4, 8)
                else None
            )
        v, large = int.from_bytes(brut, "little"), 8 * self.taille
        if self.bit:
            v, large = (v >> self.bit[0]) & ((1 << self.bit[1]) - 1), self.bit[1]
        if self.nature in ("int", "enum") and v >> (large - 1):
            v -= 1 << large
        return v


def lit_rvndesc(texte: str) -> Dict[str, Champ]:
    champs, dernier = {}, None
    for ligne in texte.splitlines():
        mots = ligne.split(" ")
        if mots[0] == "field":
            dernier = Champ(mots[3], int(mots[4]), int(mots[5]), int(mots[6]))
            chemin = " ".join(mots[9:])
            assert chemin not in champs, "chemin en double : " + chemin
            champs[chemin] = dernier
        elif mots[0] == "bits":
            dernier.bit = (int(mots[1]), int(mots[2]))
    return champs


# -- comparaison -----------------------------------------------------------------
def compare(
    t: Type, scry: Optional[model.Struct], taille: int, alignement: int, releves
) -> List[str]:
    """Les ecarts entre Scry et le compilateur pour un type, en clair."""
    if scry is None:
        return ["type absent du modele"]
    ecarts = []
    if scry.size != taille:
        ecarts.append("sizeof : Scry %s, compilateur %d" % (scry.size, taille))
    if scry.align != alignement:
        ecarts.append("alignof : Scry %s, compilateur %d" % (scry.align, alignement))
    if ecarts:
        return ecarts
    champs = {}
    if scry.fields:
        canal = raven.select_types([scry], [scry.name])
        champs = lit_rvndesc(raven.build(canal)[0])
    vus = set()
    par_chemin = {}
    for f, _ in scry.walk():
        par_chemin.setdefault(f.access_path, f)
    if t.donnees and not releves:
        return []
    for i, d in enumerate(t.donnees):
        r = releves[i]
        zero, un = bytes.fromhex(r[1]), bytes.fromhex(r[3])
        vrais = [
            8 * o + b for o in range(taille) for b in range(8) if not ((zero[o] ^ un[o]) >> b) & 1
        ]
        ou = "%s%s" % (d.cxx, " : %d" % d.bits if d.bits else "")
        c = champs.get(d.chemin)
        if c is None:
            ecarts.append("%s : absent du .rvndesc" % ou)
            continue
        vus.add(d.chemin)
        if d.indice >= c.nombre:
            ecarts.append("%s : element %d, le .rvndesc en decrit %d" % (ou, d.indice, c.nombre))
            continue
        # long double sous gcc : 16 octets dont 10 ecrits ; memset les ecrit tous, donc compares.
        if c.nature == "other" and d.bits and vrais[-1] // 8 - vrais[0] // 8 == 8:
            # 'packed' : plus de 64 bits a cheval. Le .rvndesc le donne en bloc d'octets.
            if (c.offset, c.taille) != (vrais[0] // 8, 9):
                ecarts.append(
                    "%s : bloc de %d octets a %d, il en occupe 9 a %d"
                    % (ou, c.taille, c.offset, vrais[0] // 8)
                )
            continue
        if list(c.bits(d.indice)) != vrais:
            ecarts.append(
                "%s (%s) : bits %s, le compilateur dit %s"
                % (ou, d.ctype, _plage(c.bits(d.indice)), _plage(vrais))
            )
            continue
        if d.nature == "bloc":
            continue
        for texte, octets in ((r[0], zero), (r[2], un)):
            vrai = float(texte) if d.nature == "reel" else int(texte)
            lu = c.valeur(octets, d.indice)
            if lu != vrai:
                ecarts.append(
                    "%s (%s) : le .rvndesc lit %s, le compilateur %s" % (ou, d.ctype, lu, vrai)
                )
                break
            f = par_chemin.get("obj." + d.cxx)
            if f is None or f.kind == model.ARRAY or f.children:
                continue
            ihm = memory.decode(memory.BufferSource(octets), f)
            if not _meme(ihm, vrai, d):
                ecarts.append(
                    "%s (%s) : l'IHM affiche %s, le compilateur %s" % (ou, d.ctype, ihm, vrai)
                )
                break
    for chemin, c in champs.items():
        if chemin not in vus and c.nature not in ("struct", "other") and not _connu(chemin, t):
            ecarts.append("%s : decrit par Scry, inconnu du generateur" % chemin)
    return ecarts


def _plage(bits):
    return "%d a %d (%d)" % (bits[0], bits[-1], len(bits)) if len(bits) else "aucun"


def _connu(chemin, t):
    """Element d'un tableau de structures dont seuls le premier et le dernier sont essayes."""
    motif = re.sub(r"\[\d+\]", "[]", chemin)
    return any(re.sub(r"\[\d+\]", "[]", d.chemin) == motif for d in t.donnees)


def _meme(ihm, vrai, d):
    if ihm is None:
        return False
    if d.nature == "reel":
        return ihm == "%.6g" % vrai
    if d.nature == "pointeur":
        return int(ihm, 16) == vrai
    if d.base == "bool":
        return ihm == ("true" if vrai else "false")
    if d.base == "char" and not d.bits:
        return ihm == repr(bytes([vrai & 0xFF]).decode("latin-1"))
    if d.nature == "enum":
        return ihm == str(vrai) or ihm.endswith("(%d)" % vrai)
    return ihm == str(vrai)


# -- un lot ------------------------------------------------------------------------
def essaie(tirage: Tirage, dossier: Path) -> Dict[str, List[str]]:
    """Nom du type -> ecarts (types sans ecart absents)."""
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "alea.h").write_text(tirage.header(), encoding="utf-8")
    (dossier / "vrai.cpp").write_text(programme(tirage), encoding="utf-8")
    exe = dossier / toolchain.exe_name("vrai")
    # /Od, -O0 : le programme ecrit dans une memoire qui n'est pas vraiment un objet.
    options = (
        ["/Od", "/bigobj", "/w"]
        if toolchain.IS_MSVC
        else ["-O0", "-w", "-fno-access-control", "-fno-strict-aliasing"]
    )
    if tirage.wsl:
        distribution, _, cxx = tirage.wsl.partition(":")
        cxx = cxx or "g++"
        ici = "cd \"$(wslpath '%s')\" && " % dossier.as_posix()
        # -fpermissive : l'adresse d'un membre d'une structure 'packed'.
        cmd = ici + (
            cxx
            + " -std=c++17 -O0 -w -fpermissive -fno-access-control -fno-strict-aliasing "
            "-DSCRY_VRAI "
            "vrai.cpp -o /tmp/$$.vrai && /tmp/$$.vrai; r=$?; rm -f /tmp/$$.vrai; exit $r"
        )
        (dossier / "vrai.sh").write_text(cmd + "\n", encoding="utf-8", newline="\n")
        chemin = "/mnt/" + dossier.drive[0].lower() + (dossier / "vrai.sh").as_posix()[2:]
        sortie = toolchain.check(["wsl", "-d", distribution, "--", "bash", chemin]).stdout
    else:
        toolchain.check(
            toolchain.compile_exe(
                [dossier / "vrai.cpp"], exe, includes=[dossier], extra=options, werror=False
            )
        )
        sortie = subprocess.run([str(exe)], capture_output=True, text=True, check=True).stdout
    tailles, releves = {}, {}
    for ligne in sortie.splitlines():
        mots = ligne.split()
        if mots[0] == "T":
            tailles[mots[1]] = (int(mots[2]), int(mots[3]))
        else:
            releves.setdefault(mots[1], {})[int(mots[2])] = mots[3:]
    ini = dossier / "scry.ini"
    castxml = toolchain.ini_castxml()
    if tirage.wsl:
        castxml = "[castxml]\ncompiler = clang\nextra_cflags = --target=x86_64-unknown-linux-gnu\n"
    ini.write_text(
        toolchain.ini_paths(output=(dossier / "out").as_posix())
        + castxml
        + "[introspection]\ninclude_non_public = true\nmax_depth = 20\n",
        encoding="utf-8",
    )
    introspecteur = Introspector(load_config(ini))
    if tirage.wsl:  # pygccxml ne cherche pas seul un compilateur sous Windows
        introspecteur.xml_config().compiler_path = "clang++ --target=x86_64-unknown-linux-gnu"
    structs = {s.name: s for s in introspecteur.parse(str(dossier / "alea.h"))}
    out = {}
    for t in tirage.types:
        e = compare(t, structs.get("alea::" + t.nom), *tailles[t.nom], releves.get(t.nom, {}))
        if e:
            out[t.nom] = e
    return out


def un_lot(graine: int, racine: str, wsl: str = "") -> Dict[str, List[str]]:
    return essaie(Tirage(graine, wsl).lot(), Path(racine) / ("lot_%d" % graine))


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--graine", type=int, default=1)
    p.add_argument("--lots", type=int, default=20)
    p.add_argument("--type", help="un seul type du lot : sa definition et ses ecarts")
    p.add_argument(
        "--wsl",
        default="",
        metavar="DISTRIBUTION[:compilateur]",
        help="l'ABI de Linux, depuis Windows (Debian, Debian:clang++-16)",
    )
    p.add_argument("--fils", type=int, default=max(1, (os.cpu_count() or 4) // 2))
    a = p.parse_args()
    if toolchain.CASTXML is None or toolchain.KIND is None:
        print("castxml ou compilateur absent")
        return 2
    if not a.wsl:
        toolchain.cxx()  # l'environnement du compilateur, une fois, avant les processus fils
    with tempfile.TemporaryDirectory(prefix="scry_alea_") as racine:
        if a.type:
            t = Tirage(a.graine, a.wsl).lot()
            print(next(x.texte for x in t.types if x.nom == a.type))
            print("\n".join(essaie(t, Path(racine)).get(a.type, ["aucun ecart"])))
            return 0
        faux, natures = 0, {}
        with concurrent.futures.ProcessPoolExecutor(a.fils) as ex:
            lots = {
                ex.submit(un_lot, g, racine, a.wsl): g for g in range(a.graine, a.graine + a.lots)
            }
            for f in concurrent.futures.as_completed(lots):
                g = lots[f]
                try:
                    ecarts = f.result()
                except Exception as exc:
                    print("graine %d : le lot n'aboutit pas : %s" % (g, str(exc)[-1500:]))
                    faux += 1
                    continue
                for nom, e in ecarts.items():
                    faux += 1
                    for x in e:
                        cle = re.sub(
                            r"\b[a-z]+\d+\b[\w.\[\]]*|\bE\d+|-?\b\d[\w.+-]*|aucun\b", "#", x
                        )
                        natures.setdefault(cle, []).append("graine %d %s : %s" % (g, nom, x))
        for cle, cas in sorted(natures.items(), key=lambda kv: -len(kv[1])):
            print("%5d  %s\n       %s" % (len(cas), cle, "\n       ".join(cas[:3])))
        print("%d types, %d en desaccord" % (a.lots * TYPES_PAR_LOT, faux))
    return 1 if faux else 0


if __name__ == "__main__":
    sys.exit(main())
