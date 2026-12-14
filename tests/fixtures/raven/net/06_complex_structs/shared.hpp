// Scenario 06 : structs complexes. Imbrication, tableaux de structures,
// tableaux de scalaires, enum, chaine. Theme : un serveur de jeu qui envoie
// un trajet a un bot, et le bot qui rend compte.
//
// Les drapeaux sont des ENTIERS MASQUES et non des champs de bits C++ : c'est
// ce que fait un protocole reel, ou la place de chaque bit est fixee par la
// specification et non par le compilateur. Le descripteur voit donc un uint32
// ordinaire.
//
// Aucun static_assert de taille, comme pour les autres scenarios :
// c'est Scry qui verifie le layout.
#pragma once

#include <cstdint>

/// Movement mode of a path step
enum class MovePhase : uint8_t {
    Idle = 0,
    Walk = 1,
    Run = 2,
    Sprint = 7,          // valeurs non contigues : un decodage par index serait faux
    Crouch = 11,
    Wait = 20
};

/// Header shared by every message of the link
struct MsgHeader {
    /// Message sequence number, strictly increasing
    uint64_t sequence;

    /// Emission time, nanoseconds since boot
    uint64_t emitted_ns;

    /// Identifier of the emitting unit
    uint16_t source_id;

    /// Protocol version
    uint8_t version;

    /// Padding to keep the layout explicit
    uint8_t reserved;
};

/// One step of the commanded path
struct PathStep {
    /// Movement mode
    MovePhase phase;

    /// Padding to keep the layout explicit
    uint8_t reserved[3];

    /// Target height in centimeters
    int32_t height_cm;

    /// Target speed in centimeters per second
    uint32_t speed_cm_s;

    /// Step duration in milliseconds
    uint32_t duration_ms;
};

/// Path command sent from the game server (A) to the bot (B)
struct ComplexCommand {
    /// Common header
    MsgHeader header;

    /// Bot nickname, NUL terminated
    char nickname[8];

    /// Commanded path, fixed size
    PathStep steps[4];

    /// Aim smoothing gains, one per axis
    double gains[3];

    /// Stamina left
    float stamina;

    /// Option flags, masked integer and not a C++ bitfield.
    /// bit 0: bot driven, bit 1: paused, bit 2: respawn, bits 8-15: team id
    uint32_t flags;
};

/// Acknowledgement sent from the bot (B) back to the game server (A)
struct ComplexReply {
    /// Common header, sequence echoes the acknowledged command
    MsgHeader header;

    /// Index of the step currently followed
    uint8_t active_step;

    /// Movement mode actually reached
    MovePhase phase;

    /// Padding to keep the layout explicit
    uint8_t reserved[2];

    /// Height reached in centimeters
    int32_t height_cm;

    /// Same mask as the command, as accepted
    uint32_t flags;
};
