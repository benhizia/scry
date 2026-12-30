#pragma once
// Tableaux const et volatile a plusieurs dimensions, en direct et par alias.
// pygccxml y perdait une dimension : 'const char noms[3][4]' etait decrit sur 3 octets.

namespace qualifies {

enum class Mode : unsigned char { Arret, Marche, Defaut = 200 };

struct Point {
    double x;
    int n;
};

typedef char Nom[4];
typedef const char NomFixe[4];
typedef float Matrice[2][3];

struct Tableaux {
    const char noms[3][4];
    volatile short mesures[2][3];          // [mV]
    const volatile int registres[2][2];
    const float cube[2][3][4];             // [m]
    const Nom alias_const[3];
    NomFixe alias_deja_const[3];
    const Matrice matrice;
    const Matrice matrices[2];
    const Point points[2][3];
    const Mode modes[2][2];
    int* const adresses[2][2];
    const unsigned char une_dimension[5];
    int fin;
};

// Les memes sans qualificatif : meme layout, meme description des elements.
struct Temoin {
    char noms[3][4];
    short mesures[2][3];                   // [mV]
    int registres[2][2];
    float cube[2][3][4];                   // [m]
    Nom alias_const[3];
    char alias_deja_const[3][4];
    Matrice matrice;
    Matrice matrices[2];
    Point points[2][3];
    Mode modes[2][2];
    int* adresses[2][2];
    unsigned char une_dimension[5];
    int fin;
};

}  // namespace qualifies
