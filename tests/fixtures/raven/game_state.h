// Headers du jeu de démonstration : ce que RAVEN observe.
// Ils jouent le rôle des headers tiers d'un vrai système observé : un jeu vidéo,
// sa boucle d'affichage et l'état d'un joueur, que sa couche réseau diffuse.
#pragma once
#include <cstdint>

namespace demo {

enum class LoopState : int32_t { Stopped = 0, Running = 1, Paused = 2 };
enum class Phase : uint8_t { Lobby, Warmup, Match, Results };

struct Position {
    double x;            ///< [m]
    double y;            ///< [m]
    float  z;            ///< [m]
};

struct PlayerState {
    uint32_t frame;
    Position pos;
    Phase    phase;
    bool     on_ground;
    float    health[4];  ///< [hp]
};

struct RenderLoop {
    LoopState state;
    uint32_t  frame_ms;
    int16_t   level;
};

} // namespace demo

extern demo::PlayerState g_player;
extern demo::RenderLoop  g_render;
