#pragma once
// Tableaux initialises dans le header : c'est le compilateur qui ecrit les octets, et le
// visualiseur C++ doit retrouver les valeurs ci-dessous (tests/test_valeurs_cpp.py).
// Il laissait vide la colonne Valeur de tout tableau de scalaires.
#include <cstdint>

namespace valeurs {

enum class Mode : std::uint8_t { Arret, Marche, Auto = 200 };

struct Point {
    std::int16_t rang{4};
    float poids[2]{0.25f, -8.0f};
};

struct Tableaux {
    float gains[4] = {1.5f, -2.0f, 3.25f, 0.0f};
    std::int32_t matrice[2][3] = {{1, 2, 3}, {-4, 5, 6}};
    Mode modes[3] = {Mode::Marche, Mode::Auto, Mode::Arret};
    char noms[2][4] = {"ab", "cd"};
    unsigned char trame[3] = {65, 66, 0};
    bool voyants[2] = {true, false};
    std::uint16_t dix[10] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9};
    Point points[2];
    double grand[5000] = {7.5};
    std::int32_t fin = 42;
};

}  // namespace valeurs
