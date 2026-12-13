#pragma once
// Enums a type sous-jacent non signe, unions anonymes, bases.
// Ajoute par Scry (revue de decembre 2026) : le rendu ImGui d'une enum non
// signee passe par une autre branche du template (switch sur unsigned long long).
#include <cstdint>

enum class Octet : std::uint8_t { Bas = 1, Haut = 200 };
enum class Large : std::uint64_t { Petit = 1, Enorme = 0x8000000000000001ull };
enum class Signe : std::int8_t { Moins = -1, Plus = 1 };

struct Socle { int s; };

struct Mesure : Socle {
    Octet octet;
    Large large;
    Signe signe;
    Octet etats[2];
    union { std::int32_t i; float f; };
    // Pas de struct anonyme ici : extension non standard (C4201 sous MSVC /W4).
    union { std::uint16_t mot; std::uint8_t octets[2]; };
};
