#pragma once
// Membres const et volatile, scalaires et tableaux, wchar_t et std::atomic.
// Ajoute par Scry (revue du 14 decembre 2026) : pygccxml ecrit 'float volatile' ou
// '::uint16_t const', que rien ne reconnaissait. Le .rvndesc decrivait ces membres
// comme des int, et ni l'IHM Python ni le visualiseur n'en affichaient la valeur ;
// le rendu ImGui lit maintenant read_at<float volatile>, qui doit compiler. Et les
// bindings pybind11 d'un tableau const ou volatile ne compilaient pas, ni donc le
// module entier.
#include <atomic>
#include <cstdint>

struct Partage {
    volatile float vitesse;
    volatile bool pret;
    volatile std::uint16_t compteur;
    volatile double historique[3];
    volatile char etiquette[8];
    const std::int32_t version = 3;
    const double gain = 1.5;
    const float seuils[2] = {0.5f, 1.5f};
    // Liste plutot que « = "sonde" » : MSVC 14.51 laisse ce tableau a zero dans une
    // globale initialisee par {} (voir tests/data/pybind_cases.h).
    const char nom[6] = {'s', 'o', 'n', 'd', 'e', '\0'};
    wchar_t lettre;
    wchar_t mot[4];                         // caracteres larges : pas une vue numpy
    std::atomic<std::uint32_t> sequence{7};  // compteur atomique : un uint32 pour le .rvndesc
    std::atomic<float> charge{0.5f};
};
