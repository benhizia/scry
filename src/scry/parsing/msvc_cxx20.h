// Inclus par castxml avant tout header lu en C++20 ou plus sous MSVC (msvc_env).
//
// castxml se presente a la STL de Microsoft comme le vrai cl : il masque __clang__. A partir
// de C++20, <type_traits> et <atomic> se servent alors d'intrinseques que seul cl possede, et
// aucun header qui inclut <string> n'etait lisible. On les remplace ici. Leur valeur ne sert
// qu'a de la metaprogrammation rare (std::is_layout_compatible) ; ce que Scry en deduirait de
// faux, les assertions d'ABI, compilees par cl, le refuseraient.
#pragma once
#if defined(__cplusplus) && defined(__has_builtin)
#if !__has_builtin(__is_layout_compatible)
#define __is_layout_compatible(...) false
#endif
#if !__has_builtin(__is_pointer_interconvertible_base_of)
#define __is_pointer_interconvertible_base_of(...) false
#endif
#if !__has_builtin(__is_pointer_interconvertible_with_class)
#define __is_pointer_interconvertible_with_class(...) false
#endif
#if !__has_builtin(__is_corresponding_member)
#define __is_corresponding_member(...) false
#endif
#if !__has_builtin(__builtin_zero_non_value_bits)
template <class T>
constexpr void __builtin_zero_non_value_bits(T*) noexcept
{
}
#endif
#endif
