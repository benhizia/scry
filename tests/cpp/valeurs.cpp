// Ecrit ce qu'affiche le visualiseur C++, pour tests/test_valeurs_cpp.py : chaque structure
// sur le motif de demo, puis sur l'instance que le compilateur a initialisee.
#include "introspection.generated.h"

#include <vector>

int main()
{
    for (std::size_t i = 0; i < scry::kStructCount; ++i) {
        const scry::StructInfo& info = scry::kStructs[i];
        std::vector<std::uint8_t> demo(info.size);
        for (std::size_t k = 0; k < demo.size(); ++k)
            demo[k] = static_cast<std::uint8_t>((k * 7 + 3) % 251);
        std::printf("@demo %s", info.name);
        info.draw(demo.data());
        if (const std::uint8_t* instance = info.default_instance()) {
            std::printf("@instance %s", info.name);
            info.draw(instance);
        }
    }
    return 0;
}
