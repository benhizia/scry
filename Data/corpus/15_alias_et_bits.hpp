/**
 * Alias de types simples et champs de bits : ce que le corpus ne couvrait pas avant les
 * structures au hasard (tests/structures_alea.py).
 */

#pragma once

#include <cstdint>

namespace alias {

typedef float Vitesse;
typedef unsigned short Altitude;
using Drapeau = bool;
using Cap = Vitesse;                  // alias d'alias
typedef const std::uint32_t Version;
typedef Altitude Paliers[3];

/// Non signee, mais aucune valeur declaree ne le montre.
enum class Mode : std::uint32_t { Arret, Montee, Croisiere, Descente, Attente, Panne };
/// Signee.
enum class Ecart : signed char { Negatif = -1, Nul, Positif };

struct Mesure {
    Vitesse vitesse;                  ///< [m/s] un float, pas un entier
    Altitude altitude;                ///< [m] non signee
    Drapeau valide;
    Cap cap;
    Paliers paliers;
    char16_t lettre;
    char32_t symbole;
};

struct Bits {
    std::uint8_t entete;
    Mode mode : 3;                    ///< Panne = 5 se lit 5, pas -3
    Ecart ecart : 2;
    int correction : 5;               ///< -3 se lit -3, pas 29
    int : 6;                          // bourrage : pas une donnee
    Altitude niveau : 9;
    bool fin : 1;
};

}  // namespace alias
