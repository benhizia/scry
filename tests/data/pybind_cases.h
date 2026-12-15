#pragma once
//
// pybind_cases.h : cas couverts par les bindings pybind11 generes et absents
// des headers d'essai de Data/, plus des variables globales de chaque nature.
// Utilise par tests/test_pybind_embed.py, qui les definit dans un hote C++
// (tests/cpp/pybind_host.cpp) et les modifie depuis Python embarque.
//

#include <array>
#include <atomic>
#include <cstdint>
#include <string>
#include <vector>

#include "test_structs_complexe.h"

namespace cases {

// Valeurs non contigues : un decodage par index serait faux.
enum class Speed : std::uint8_t
{
    Off  = 0,
    Slow = 3,
    Fast = 10,
    Max  = 255
};

struct Sample
{
    double               values[4];   // tableau numerique 1D : vue numpy
    std::int16_t         grid[2][3];  // tableau 2D : vue numpy (2, 3)
    std::array<float, 3> vec;         // std::array numerique
    Speed                speed;       // enum a valeurs non contigues
    std::uint32_t        mode  : 3;   // champs de bits dans une meme unite
    std::uint32_t        armed : 1;
    std::uint32_t        level : 12;
    char                 tag[8];      // chaine : 7 caracteres au plus
    int                  from;        // mot-cle Python : from_

    union                             // union anonyme : membres promus
    {
        std::uint32_t raw;
        float         as_float;
    };

    struct                            // struct anonyme, membre nomme
    {
        std::uint16_t lo;
        std::uint16_t hi;
    } pair;
};

/// Une base documentee.
struct Base
{
    int base_value;   // valeur portee par la base
    double weight;
};

// Heritage : les membres de la base s'atteignent depuis la derivee.
struct Child : Base
{
    int extra;
};

// Membre prive : jamais nomme par les bindings, meme avec include_non_public.
class Hidden
{
    int secret_ = 5;

public:
    int shown = 1;
};

struct Repere
{
    double lat;
    double lon;
};

// Conteneurs STL et paires pointeur + compteur : ce dont les interfaces
// reelles sont pleines, et qui n'etait pas exposable.
struct Piste
{
    std::vector<double>      gains;     // numerique : vue numpy
    std::vector<Repere>      reperes;   // structures : sequence par reference
    std::vector<std::string> noms;      // chaines : par copie
    std::vector<Speed>       allures;   // enums
    std::vector<bool>        drapeaux;  // specialisation a bits : non liable
    const std::vector<Repere> figes{};  // const d'agregats : non liable

    Repere*       bornes = nullptr;     // paire pointeur + compteur, declaree
    int           nb_bornes = 0;        //   dans [pybind] spans
    const double* mesures = nullptr;
    std::uint16_t nb_mesures = 0;
    void*         opaque = nullptr;     // declare en span mais non liable
    int           nb_opaque = 0;
};

// Methodes : ce qui fait passer un script de « reposer des variables » a
// « piloter ». Toutes definies dans la classe, donc liables sans la
// bibliotheque du tiers.
struct Moteur
{
    double regime = 0.0;
    Speed  allure = Speed::Off;

    /// Remet le moteur a l'arret.
    void   couper() { regime = 0.0; allure = Speed::Off; }
    void   pousser(double delta, int repetitions = 1)
    {
        for (int i = 0; i < repetitions; ++i)
            regime += delta;
    }
    double marge(double plafond) const { return plafond - regime; }
    void   choisir(Speed v) { allure = v; }
    Speed  choisie() const { return allure; }
    // Surcharge : seule la signature exacte les distingue.
    int    calibrer(int pas) { return pas; }
    int    calibrer(double pas) { return static_cast<int>(pas); }
    static int version() { return 7; }
    // Vue sur un membre : ecrire dedans doit ecrire dans le moteur.
    Sample& echantillon() { return vu_; }
    // Non liees, chacune pour une raison differente, dite en commentaire dans
    // le header genere.
    virtual int virtuelle() { return 1; }
    int declaree();                       // definie dans aucune unite

private:
    Sample vu_{};
    int    cachee() { return 1; }         // privee : innommable hors de la classe
};


// Structure partagee avec un autre thread ou un materiel : membres volatile,
// scalaires et tableaux, et tableaux const. Les bindings d'un tableau volatile
// ou const ne compilaient pas, ni donc le module entier (revue du 14 decembre 2026).
struct Partage
{
    volatile float  vitesse;
    volatile double historique[3];
    volatile char   etiquette[8];
    const float     seuils[2] = {0.5f, 1.5f};
    // Pas « = "sonde" » : MSVC 14.51 laisse alors a zero le tableau d'une globale
    // initialisee par {} (une locale, elle, recoit bien "sonde").
    const char      nom[6] = {'s', 'o', 'n', 'd', 'e', '\0'};
    std::atomic<std::uint32_t> sequence{0};  // load() et store() depuis Python
};

// Variables globales : exposees par reference dans le module embarque.
extern Partage g_partage;               // membres volatile et const
extern Sample g_sample;                 // structure : vue
extern Sample* g_current;               // pointeur : vue sur l'objet pointe, ou None
extern Speed g_speed;                   // enum
extern double g_gains[3];               // tableau numerique : vue numpy
extern char g_callsign[8];              // chaine
extern const int g_version;             // constante : lecture seule
extern testgen::FlightPlan g_plan;      // structure avec STL, tableaux de structs
extern testgen::SensorSample g_sensors[4];  // tableau de structures
static int s_internal = 0;              // static : jamais expose
extern Child g_child;                   // enfant documente
extern Hidden g_hidden;
extern Moteur g_moteur;
extern Piste g_piste;
extern std::vector<double> g_serie;     // vector global numerique
extern std::vector<Repere> g_reperes;   // vector global de structures

namespace inner {
extern std::uint32_t g_ticks;           // namespace imbrique : sut.cases.inner
}

// Fonctions libres. Definies ici, donc liables sans la bibliotheque du tiers.
inline void remettre_a_zero() { g_sample.from = 0; g_sample.speed = Speed::Off; }

/// Applique une allure et rend le regime resultant.
inline double appliquer(Moteur& m, Speed v, double delta = 2.5)
{
    m.choisir(v);
    m.pousser(delta);
    return m.regime;
}

// Fait grandir un vector depuis le C++ : c'est ce qui met a l'epreuve une vue
// gardee par un script, puisqu'un push_back peut deplacer tout le tampon.
inline void ajouter_repere(Piste& p, double lat, double lon)
{
    p.reperes.push_back(Repere{lat, lon});
}

inline Moteur&     moteur_courant() { return g_moteur; }
inline const char* etiquette() { return "cases"; }
inline int         additionner(int a, int b) { return a + b; }
inline double      additionner(double a, double b) { return a + b; }
double             compute_trim(const Sample& s);   // declaree seulement : non liee
inline int         journaliser(const char* f, ...) { (void)f; return 0; }  // variadique

namespace util {
inline int doubler(int v) { return 2 * v; }
}  // namespace util

}  // namespace cases
