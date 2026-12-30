// Faux Dear ImGui : tout ce qu'appelle le header genere par Scry, ecrit sur la sortie
// standard au lieu d'etre dessine. Une ligne par ligne du tableau, cellules separees par
// des tabulations, tout ouvert. Sert a relire les VALEURS affichees par le visualiseur C++
// (tests/test_valeurs_cpp.py) ; le vrai ImGui est compile par tests/test_corpus.py.
#pragma once

#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <string>

typedef std::uint32_t ImU32;
typedef int ImGuiTableFlags;
typedef int ImGuiTreeNodeFlags;
#define IM_COL32(r, g, b, a) (static_cast<ImU32>(r) | (static_cast<ImU32>(g) << 8) | \
                              (static_cast<ImU32>(b) << 16) | (static_cast<ImU32>(a) << 24))

enum { ImGuiTableFlags_BordersInnerV = 1, ImGuiTableFlags_RowBg = 2, ImGuiTableFlags_Resizable = 4,
       ImGuiTableFlags_ScrollY = 8, ImGuiTableFlags_SizingStretchProp = 16 };
enum { ImGuiTableColumnFlags_WidthStretch = 1, ImGuiTableColumnFlags_WidthFixed = 2 };
enum { ImGuiTreeNodeFlags_SpanFullWidth = 1, ImGuiTreeNodeFlags_OpenOnArrow = 2,
       ImGuiTreeNodeFlags_OpenOnDoubleClick = 4, ImGuiTreeNodeFlags_Leaf = 8,
       ImGuiTreeNodeFlags_NoTreePushOnOpen = 16, ImGuiTreeNodeFlags_DefaultOpen = 32 };
enum { ImGuiCol_Text = 0 };

struct ImGuiTextBuffer
{
    std::string text;
    const char* begin() const { return text.c_str(); }
    const char* end() const { return text.c_str() + text.size(); }
    void appendf(const char* fmt, ...)
    {
        char part[1024];
        va_list args;
        va_start(args, fmt);
        std::vsnprintf(part, sizeof(part), fmt, args);
        va_end(args);
        text += part;
    }
};

namespace ImGui {
inline bool BeginTable(const char*, int, ImGuiTableFlags) { return true; }
inline void EndTable() { std::printf("\n"); }
inline void TableSetupScrollFreeze(int, int) {}
inline void TableSetupColumn(const char*, int, float) {}
inline void TableHeadersRow() {}
inline void TableNextRow() { std::printf("\n"); }
inline void TableNextColumn() { std::printf("\t"); }
inline void PushStyleColor(int, ImU32) {}
inline void PopStyleColor() {}
inline void PushID(int) {}
inline void PopID() {}
inline bool IsItemHovered() { return false; }
inline void SetTooltip(const char*, ...) {}
inline void TreePop() {}
inline bool TreeNodeEx(const char* label, ImGuiTreeNodeFlags)
{
    const std::string s(label);
    std::printf("%s", s.substr(0, s.find("##")).c_str());
    return true;
}
inline void TextUnformatted(const char* text, const char* end = nullptr)
{
    std::printf("%s", (end != nullptr ? std::string(text, end) : std::string(text)).c_str());
}
inline void Text(const char* fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    std::vprintf(fmt, args);
    va_end(args);
}
inline void TextDisabled(const char*, ...) {}   // remarques : pas des valeurs
}  // namespace ImGui
