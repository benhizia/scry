// =============================================================================
//  Scry - visualiseur C++ natif
//
//  Affiche les structures avec les fonctions de rendu GENEREES par Scry
//  (introspection.generated.h). Si cet executable compile, les static_assert
//  d'ABI du header genere sont passes : les offsets affiches sont ceux du
//  compilateur, dans cette configuration de build.
//
//  Trois sources d'octets :
//    - instance C++ : un objet construit par defaut, initialiseurs de membres
//      compris. Indisponible pour un type abstrait ou non constructible ;
//    - motif de demo : un buffer rempli par (i * 7 + 3) % 251, exactement les
//      octets de scry.runtime.memory.make_demo_buffer. L'IHM Python en mode
//      demo doit afficher les memes valeurs ;
//    - memoire partagee : un canal Scry (scry_shm.h) publie par un autre
//      processus, 'scry producer' ou l'application elle-meme, relu a chaque
//      frame par copie coherente (seqlock).
//
//  Compile par 'scry viewer' (scry/viewer/build.py), qui fournit les -I vers
//  ImGui, ses backends, le dossier Generated et les headers sources.
//  Fenetre Win32 et DirectX 11 : rien a installer hors du Windows SDK. La
//  partie plateforme suit examples/example_win32_directx11 de Dear ImGui.
// =============================================================================

#include "introspection.generated.h"
#include "scry_shm.h"

#include "imgui.h"
#include "imgui_impl_dx11.h"
#include "imgui_impl_win32.h"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <d3d11.h>

#include <cstdint>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

// Namespace du code genere, [codegen] namespace de scry.ini.
#ifndef SCRY_NS
#define SCRY_NS scry
#endif
namespace gen = SCRY_NS;

// -----------------------------------------------------------------------------
// Etat et donnees
// -----------------------------------------------------------------------------
namespace {

enum class Source { Instance, Demo, Shm };

// Nom du segment par defaut, [shm] name de scry.ini, passe par scry viewer.
#ifndef SCRY_SHM_NAME
#define SCRY_SHM_NAME "scry_demo"
#endif

struct ViewerState
{
    std::size_t selected = 0;
    int source = 0;  // Source, en int pour ImGui::RadioButton

    // Memoire partagee
    char shm_name[64] = SCRY_SHM_NAME;
    std::unique_ptr<scry::shm::Reader> reader;
    std::vector<std::uint8_t> shm_bytes;
    std::uint64_t shm_sequence = 0;
    std::string shm_error;
    double shm_retry_at = 0.0;
};

// Ouvre le canal au besoin, puis en prend une copie coherente. Un segment
// absent est retente deux fois par seconde : le producteur peut demarrer
// apres le visualiseur.
void poll_shm(ViewerState& state)
{
    if (!state.reader) {
        if (ImGui::GetTime() < state.shm_retry_at)
            return;
        state.shm_retry_at = ImGui::GetTime() + 0.5;
        try {
            state.reader = std::make_unique<scry::shm::Reader>(state.shm_name);
        } catch (const std::exception& e) {
            state.shm_error = e.what();
            return;
        }
        state.shm_error.clear();
        state.shm_bytes.assign(state.reader->payload_size(), 0);
        state.shm_sequence = 0;
        // Selectionne la structure que le segment annonce.
        for (std::size_t k = 0; k < gen::kStructCount; ++k)
            if (std::strcmp(gen::kStructs[k].name, state.reader->type_name()) == 0)
                state.selected = k;
    }
    const std::uint64_t seq = state.reader->snapshot(state.shm_bytes.data());
    if (seq != 0)
        state.shm_sequence = seq;
    else if (state.reader->stale())
        state.reader.reset();  // producteur relance avec une autre structure : reconnexion
}

// Meme motif que make_demo_buffer cote Python, un buffer par structure.
const std::uint8_t* demo_buffer(std::size_t index)
{
    static std::vector<std::vector<std::uint8_t>> buffers(gen::kStructCount);
    std::vector<std::uint8_t>& buffer = buffers[index];
    if (buffer.empty()) {
        buffer.resize(gen::kStructs[index].size);
        for (std::size_t i = 0; i < buffer.size(); ++i)
            buffer[i] = static_cast<std::uint8_t>((i * 7 + 3) % 251);
    }
    return buffer.data();
}

const char* build_label()
{
#if defined(_DEBUG)
    return "runtime debug (/MDd), _ITERATOR_DEBUG_LEVEL=" _CRT_STRINGIZE(_ITERATOR_DEBUG_LEVEL);
#else
    return "runtime release (/MD), _ITERATOR_DEBUG_LEVEL=" _CRT_STRINGIZE(_ITERATOR_DEBUG_LEVEL);
#endif
}

// -----------------------------------------------------------------------------
// Theme : la palette et les polices de l'IHM Python (scry/ui/theme.py). Violet pour
// designer, orange pour le padding seulement.
// -----------------------------------------------------------------------------
constexpr ImVec4 rgb(unsigned code, float alpha = 1.0f)
{
    return ImVec4(((code >> 16) & 0xFF) / 255.0f, ((code >> 8) & 0xFF) / 255.0f,
                  (code & 0xFF) / 255.0f, alpha);
}

const ImVec4 kBg = rgb(0x0E1116), kSurface = rgb(0x151A21), kRaised = rgb(0x1B222B);
const ImVec4 kLine = rgb(0x262E39), kLineStrong = rgb(0x3A4554);
const ImVec4 kText = rgb(0xE6EAF0), kMuted = rgb(0x8B96A5);
const ImVec4 kAccent = rgb(0xB79CF7), kAccentBg = rgb(0x2F2650);
const ImVec4 kPaddingColor = rgb(0xF2A93B), kErrorColor = rgb(0xF06A6A);

ImFont* g_title = nullptr;  // Inter demi-gras ; nullptr : police courante
ImFont* g_mono = nullptr;   // JetBrains Mono, pour le code et les valeurs

constexpr float kTextSize = 15.0f, kMonoSize = 16.0f;

// Dossier des polices du paquet Python, passe par scry viewer.
#ifndef SCRY_FONTS_DIR
#define SCRY_FONTS_DIR ""
#endif

ImFont* load_font(const char* file, float size)
{
    ImFontConfig config;
    config.Flags |= ImFontFlags_NoLoadError;  // fichier absent : nullptr
    const std::string path = std::string(SCRY_FONTS_DIR) + "/" + file;
    return ImGui::GetIO().Fonts->AddFontFromFileTTF(path.c_str(), size, &config);
}

void apply_theme(float scale)
{
    ImGuiStyle& s = ImGui::GetStyle();
    s.WindowPadding = ImVec2(12, 10);
    s.FramePadding = ImVec2(9, 5);
    s.CellPadding = ImVec2(8, 4);
    s.ItemSpacing = ImVec2(9, 7);
    s.ItemInnerSpacing = ImVec2(7, 5);
    s.IndentSpacing = 18;
    s.ScrollbarSize = 12;
    s.ChildRounding = 10;
    s.FrameRounding = 7;
    s.PopupRounding = 8;
    s.ScrollbarRounding = 6;
    s.WindowBorderSize = 0;
    s.FrameBorderSize = 1;
    s.ScaleAllSizes(scale);
    s.FontScaleDpi = scale;

    ImVec4* c = s.Colors;
    const ImVec4 none(0, 0, 0, 0);
    c[ImGuiCol_Text] = kText;
    c[ImGuiCol_TextDisabled] = kMuted;
    c[ImGuiCol_WindowBg] = kBg;
    c[ImGuiCol_ChildBg] = kSurface;
    c[ImGuiCol_PopupBg] = kRaised;
    c[ImGuiCol_Border] = c[ImGuiCol_Separator] = kLine;
    c[ImGuiCol_FrameBg] = c[ImGuiCol_Button] = kRaised;
    c[ImGuiCol_FrameBgHovered] = c[ImGuiCol_FrameBgActive] = c[ImGuiCol_ButtonHovered] = kLine;
    c[ImGuiCol_ButtonActive] = c[ImGuiCol_SeparatorHovered] = kLineStrong;
    c[ImGuiCol_Header] = c[ImGuiCol_HeaderActive] = kAccentBg;
    c[ImGuiCol_HeaderHovered] = kLine;
    c[ImGuiCol_CheckMark] = c[ImGuiCol_NavCursor] = c[ImGuiCol_SeparatorActive] = kAccent;
    c[ImGuiCol_TextSelectedBg] = rgb(0xB79CF7, 0.30f);
    c[ImGuiCol_ScrollbarBg] = c[ImGuiCol_TableRowBg] = none;
    c[ImGuiCol_ScrollbarGrab] = kLineStrong;
    c[ImGuiCol_ScrollbarGrabHovered] = kMuted;
    c[ImGuiCol_ScrollbarGrabActive] = kAccent;
    c[ImGuiCol_TableHeaderBg] = kRaised;
    c[ImGuiCol_TableBorderStrong] = c[ImGuiCol_TableBorderLight] = kLine;
    c[ImGuiCol_TableRowBgAlt] = rgb(0x1B222B, 0.45f);

    // La premiere chargee est celle par defaut.
    if (load_font("Inter-Regular.ttf", kTextSize) == nullptr)
        return;
    g_title = load_font("Inter-SemiBold.ttf", kTextSize);
    g_mono = load_font("JetBrainsMono-Regular.ttf", kMonoSize);
}

void draw_title(const char* text)
{
    ImGui::PushFont(g_title, 0.0f);
    ImGui::TextUnformatted(text);
    ImGui::PopFont();
}

// -----------------------------------------------------------------------------
// Interface : meme organisation que l'IHM Python, liste a gauche et
// tree-table genere a droite.
// -----------------------------------------------------------------------------
void draw_structs(ViewerState& state)
{
    draw_title("Structures");
    ImGui::SameLine();
    ImGui::TextDisabled("(%zu)", gen::kStructCount);
    const ImGuiTableFlags flags = ImGuiTableFlags_RowBg | ImGuiTableFlags_ScrollY |
                                  ImGuiTableFlags_SizingStretchProp;
    if (!ImGui::BeginTable("liste", 3, flags))
        return;
    ImGui::TableSetupScrollFreeze(0, 1);
    ImGui::TableSetupColumn("Nom", ImGuiTableColumnFlags_WidthStretch, 1.0f);
    ImGui::TableSetupColumn("sizeof", ImGuiTableColumnFlags_WidthFixed, 4.0f * ImGui::GetFontSize());
    ImGui::TableSetupColumn("pad", ImGuiTableColumnFlags_WidthFixed, 3.0f * ImGui::GetFontSize());
    ImGui::TableHeadersRow();
    ImGui::PushFont(g_mono, g_mono != nullptr ? kMonoSize : 0.0f);
    for (std::size_t i = 0; i < gen::kStructCount; ++i) {
        const gen::StructInfo& info = gen::kStructs[i];
        ImGui::TableNextRow();
        ImGui::TableNextColumn();
        ImGui::PushID(static_cast<int>(i));
        char label[512];
        std::snprintf(label, sizeof(label), "%s%s", info.name, info.polymorphic ? "  (v)" : "");
        if (ImGui::Selectable(label, state.selected == i, ImGuiSelectableFlags_SpanAllColumns))
            state.selected = i;
        if (ImGui::IsItemHovered() && info.default_instance() == nullptr)
            ImGui::SetTooltip("Abstrait, non constructible par défaut, ou constructeur\n"
                              "défini hors du header : seul le motif de démo est disponible.");
        ImGui::PopID();
        ImGui::TableNextColumn();
        ImGui::Text("%zu", info.size);
        ImGui::TableNextColumn();
        if (info.padding)
            ImGui::TextColored(kPaddingColor, "%zu", info.padding);
        else
            ImGui::TextDisabled("0");
    }
    ImGui::PopFont();
    ImGui::EndTable();
}

void draw_members(ViewerState& state)
{
    const gen::StructInfo& info = gen::kStructs[state.selected];
    draw_title(info.name);
    ImGui::SameLine();
    ImGui::TextDisabled("sizeof %zu   alignof %zu   padding %zu%s", info.size, info.align,
                        info.padding, info.polymorphic ? "   polymorphe" : "");

    if (state.source == static_cast<int>(Source::Shm)) {
        if (!state.reader) {
            ImGui::TextColored(kErrorColor, "Canal '%s' indisponible : %s", state.shm_name,
                               state.shm_error.c_str());
            return;
        }
        if (state.reader->payload_size() != info.size) {
            ImGui::TextColored(kErrorColor, "Le canal publie %s (%zu o), pas cette structure.",
                               state.reader->type_name(), state.reader->payload_size());
            return;
        }
        if (state.shm_sequence == 0) {
            ImGui::TextDisabled("En attente d'une première publication...");
            return;
        }
    }
    const std::uint8_t* base = state.source == static_cast<int>(Source::Instance)
                                   ? info.default_instance()
                               : state.source == static_cast<int>(Source::Demo)
                                   ? demo_buffer(state.selected)
                                   : state.shm_bytes.data();
    if (base == nullptr) {
        ImGui::TextColored(kErrorColor, "Type abstrait, non constructible par défaut, ou "
                                          "constructeur défini hors du header : passer en "
                                          "motif de démo.");
        return;
    }
    ImGui::PushFont(g_mono, g_mono != nullptr ? kMonoSize : 0.0f);
    info.draw(base);
    ImGui::PopFont();
}

void draw_ui(ViewerState& state)
{
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(viewport->WorkPos);
    ImGui::SetNextWindowSize(viewport->WorkSize);
    const ImGuiWindowFlags root_flags = ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoMove |
                                        ImGuiWindowFlags_NoSavedSettings |
                                        ImGuiWindowFlags_NoBringToFrontOnFocus;
    ImGui::PushStyleVar(ImGuiStyleVar_WindowRounding, 0.0f);
    ImGui::Begin("Scry viewer", nullptr, root_flags);
    ImGui::PopStyleVar();

    // Barre d'outils
    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted("Mémoire");
    ImGui::SameLine();
    ImGui::RadioButton("instance C++ (initialiseurs par défaut)", &state.source,
                       static_cast<int>(Source::Instance));
    ImGui::SameLine();
    ImGui::RadioButton("motif de démo", &state.source, static_cast<int>(Source::Demo));
    if (ImGui::IsItemHovered())
        ImGui::SetTooltip("Buffer rempli par (i * 7 + 3) %% 251 : les mêmes octets que\n"
                          "l'IHM Python en mode motif de démo.");
    ImGui::SameLine();
    const bool was_shm = state.source == static_cast<int>(Source::Shm);
    ImGui::RadioButton("mémoire partagée", &state.source, static_cast<int>(Source::Shm));
    if (ImGui::IsItemHovered())
        ImGui::SetTooltip("Canal Scry publié par un autre processus (scry producer, ou\n"
                          "scry::shm::Publisher dans l'application), relu à chaque image.");
    ImGui::SameLine();
    ImGui::SetNextItemWidth(140.0f);
    if (ImGui::InputText("##segment", state.shm_name, sizeof(state.shm_name)))
        state.reader.reset();  // nouveau nom : reconnexion
    if (state.source == static_cast<int>(Source::Shm)) {
        if (!was_shm)
            state.shm_retry_at = 0.0;
        poll_shm(state);
        ImGui::SameLine();
        if (state.reader)
            ImGui::TextDisabled("publication %llu",
                                static_cast<unsigned long long>(state.shm_sequence / 2));
        else
            ImGui::TextColored(kErrorColor, "indisponible");
    } else {
        state.reader.reset();
    }
    ImGui::SameLine();
    ImGui::TextDisabled("   |   ImGui %s   |   %s", IMGUI_VERSION, build_label());

    const float reserve = ImGui::GetFrameHeightWithSpacing();
    if (ImGui::BeginTable("layout", 2, ImGuiTableFlags_Resizable | ImGuiTableFlags_NoPadOuterX)) {
        ImGui::TableSetupColumn("Structures", ImGuiTableColumnFlags_WidthStretch, 0.25f);
        ImGui::TableSetupColumn("Membres", ImGuiTableColumnFlags_WidthStretch, 0.75f);
        ImGui::TableNextRow();
        ImGui::TableNextColumn();
        if (ImGui::BeginChild("liste", ImVec2(0.0f, -reserve), ImGuiChildFlags_Borders))
            draw_structs(state);
        ImGui::EndChild();
        ImGui::TableNextColumn();
        if (ImGui::BeginChild("membres", ImVec2(0.0f, -reserve), ImGuiChildFlags_Borders))
            draw_members(state);
        ImGui::EndChild();
        ImGui::EndTable();
    }

    ImGui::TextDisabled("%zu structure(s)   |   static_assert d'ABI validés à la compilation "
                        "pour cette configuration", gen::kStructCount);
    ImGui::End();
}

}  // namespace

// -----------------------------------------------------------------------------
// Plateforme : Win32 + DirectX 11, d'apres l'exemple officiel de Dear ImGui
// -----------------------------------------------------------------------------
static ID3D11Device* g_pd3dDevice = nullptr;
static ID3D11DeviceContext* g_pd3dDeviceContext = nullptr;
static IDXGISwapChain* g_pSwapChain = nullptr;
static bool g_SwapChainOccluded = false;
static UINT g_ResizeWidth = 0, g_ResizeHeight = 0;
static ID3D11RenderTargetView* g_mainRenderTargetView = nullptr;

static bool CreateDeviceD3D(HWND hWnd);
static void CleanupDeviceD3D();
static void CreateRenderTarget();
static void CleanupRenderTarget();
static LRESULT WINAPI WndProc(HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam);

// Options : --demo demarre en motif de demo, --shm [NOM] sur un canal de
// memoire partagee, --struct NOM sur une structure.
static void parse_args(int argc, char** argv, ViewerState& state)
{
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--demo") == 0) {
            state.source = static_cast<int>(Source::Demo);
        } else if (std::strcmp(argv[i], "--shm") == 0) {
            state.source = static_cast<int>(Source::Shm);
            if (i + 1 < argc && argv[i + 1][0] != '-') {
                std::strncpy(state.shm_name, argv[++i], sizeof(state.shm_name) - 1);
                state.shm_name[sizeof(state.shm_name) - 1] = '\0';
            }
        } else if (std::strcmp(argv[i], "--struct") == 0 && i + 1 < argc) {
            const char* wanted = argv[++i];
            for (std::size_t k = 0; k < gen::kStructCount; ++k)
                if (std::strcmp(gen::kStructs[k].name, wanted) == 0)
                    state.selected = k;
        }
    }
}

int main(int argc, char** argv)
{
    ViewerState state;
    parse_args(argc, argv, state);

    ImGui_ImplWin32_EnableDpiAwareness();
    const float main_scale = ImGui_ImplWin32_GetDpiScaleForMonitor(
        ::MonitorFromPoint(POINT{0, 0}, MONITOR_DEFAULTTOPRIMARY));

    WNDCLASSEXW wc = {sizeof(wc), CS_CLASSDC, WndProc, 0L, 0L, GetModuleHandle(nullptr),
                      nullptr, nullptr, nullptr, nullptr, L"ScryViewer", nullptr};
    ::RegisterClassExW(&wc);
    HWND hwnd = ::CreateWindowW(wc.lpszClassName, L"Scry - visualiseur C++ natif",
                                WS_OVERLAPPEDWINDOW, 100, 100, static_cast<int>(1600 * main_scale),
                                static_cast<int>(900 * main_scale), nullptr, nullptr,
                                wc.hInstance, nullptr);

    if (!CreateDeviceD3D(hwnd)) {
        CleanupDeviceD3D();
        ::UnregisterClassW(wc.lpszClassName, wc.hInstance);
        return 1;
    }
    ::ShowWindow(hwnd, SW_SHOWDEFAULT);
    ::UpdateWindow(hwnd);

    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
    io.IniFilename = nullptr;  // layout recalcule a chaque frame, rien a sauver

    apply_theme(main_scale);

    ImGui_ImplWin32_Init(hwnd);
    ImGui_ImplDX11_Init(g_pd3dDevice, g_pd3dDeviceContext);

    const float clear_color[4] = {kBg.x, kBg.y, kBg.z, 1.0f};

    bool done = false;
    while (!done) {
        MSG msg;
        while (::PeekMessage(&msg, nullptr, 0U, 0U, PM_REMOVE)) {
            ::TranslateMessage(&msg);
            ::DispatchMessage(&msg);
            if (msg.message == WM_QUIT)
                done = true;
        }
        if (done)
            break;

        if (g_SwapChainOccluded && g_pSwapChain->Present(0, DXGI_PRESENT_TEST) == DXGI_STATUS_OCCLUDED) {
            ::Sleep(10);
            continue;
        }
        g_SwapChainOccluded = false;

        if (g_ResizeWidth != 0 && g_ResizeHeight != 0) {
            CleanupRenderTarget();
            g_pSwapChain->ResizeBuffers(0, g_ResizeWidth, g_ResizeHeight, DXGI_FORMAT_UNKNOWN, 0);
            g_ResizeWidth = g_ResizeHeight = 0;
            CreateRenderTarget();
        }

        ImGui_ImplDX11_NewFrame();
        ImGui_ImplWin32_NewFrame();
        ImGui::NewFrame();

        draw_ui(state);

        ImGui::Render();
        g_pd3dDeviceContext->OMSetRenderTargets(1, &g_mainRenderTargetView, nullptr);
        g_pd3dDeviceContext->ClearRenderTargetView(g_mainRenderTargetView, clear_color);
        ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());

        const HRESULT hr = g_pSwapChain->Present(1, 0);
        g_SwapChainOccluded = (hr == DXGI_STATUS_OCCLUDED);
    }

    ImGui_ImplDX11_Shutdown();
    ImGui_ImplWin32_Shutdown();
    ImGui::DestroyContext();

    CleanupDeviceD3D();
    ::DestroyWindow(hwnd);
    ::UnregisterClassW(wc.lpszClassName, wc.hInstance);
    return 0;
}

static bool CreateDeviceD3D(HWND hWnd)
{
    DXGI_SWAP_CHAIN_DESC sd;
    ZeroMemory(&sd, sizeof(sd));
    sd.BufferCount = 2;
    sd.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    sd.BufferDesc.RefreshRate.Numerator = 60;
    sd.BufferDesc.RefreshRate.Denominator = 1;
    sd.Flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_MODE_SWITCH;
    sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    sd.OutputWindow = hWnd;
    sd.SampleDesc.Count = 1;
    sd.Windowed = TRUE;
    sd.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;

    const UINT createDeviceFlags = 0;
    D3D_FEATURE_LEVEL featureLevel;
    const D3D_FEATURE_LEVEL featureLevelArray[2] = {D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_10_0};
    HRESULT res = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
                                                createDeviceFlags, featureLevelArray, 2,
                                                D3D11_SDK_VERSION, &sd, &g_pSwapChain,
                                                &g_pd3dDevice, &featureLevel, &g_pd3dDeviceContext);
    if (res == DXGI_ERROR_UNSUPPORTED)  // pas de GPU : pilote logiciel WARP
        res = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_WARP, nullptr,
                                            createDeviceFlags, featureLevelArray, 2,
                                            D3D11_SDK_VERSION, &sd, &g_pSwapChain, &g_pd3dDevice,
                                            &featureLevel, &g_pd3dDeviceContext);
    if (res != S_OK)
        return false;
    CreateRenderTarget();
    return true;
}

static void CleanupDeviceD3D()
{
    CleanupRenderTarget();
    if (g_pSwapChain) { g_pSwapChain->Release(); g_pSwapChain = nullptr; }
    if (g_pd3dDeviceContext) { g_pd3dDeviceContext->Release(); g_pd3dDeviceContext = nullptr; }
    if (g_pd3dDevice) { g_pd3dDevice->Release(); g_pd3dDevice = nullptr; }
}

static void CreateRenderTarget()
{
    ID3D11Texture2D* pBackBuffer = nullptr;
    g_pSwapChain->GetBuffer(0, IID_PPV_ARGS(&pBackBuffer));
    g_pd3dDevice->CreateRenderTargetView(pBackBuffer, nullptr, &g_mainRenderTargetView);
    pBackBuffer->Release();
}

static void CleanupRenderTarget()
{
    if (g_mainRenderTargetView) { g_mainRenderTargetView->Release(); g_mainRenderTargetView = nullptr; }
}

extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND hWnd, UINT msg, WPARAM wParam,
                                                             LPARAM lParam);

static LRESULT WINAPI WndProc(HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam)
{
    if (ImGui_ImplWin32_WndProcHandler(hWnd, msg, wParam, lParam))
        return true;
    switch (msg) {
    case WM_SIZE:
        if (wParam == SIZE_MINIMIZED)
            return 0;
        g_ResizeWidth = static_cast<UINT>(LOWORD(lParam));
        g_ResizeHeight = static_cast<UINT>(HIWORD(lParam));
        return 0;
    case WM_SYSCOMMAND:
        if ((wParam & 0xfff0) == SC_KEYMENU)  // pas de menu ALT
            return 0;
        break;
    case WM_DESTROY:
        ::PostQuitMessage(0);
        return 0;
    }
    return ::DefWindowProcW(hWnd, msg, wParam, lParam);
}
