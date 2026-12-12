---
name: cpp
description: "Entry point for C++ work: C++20 with CMake, a host-free core library beside adapters, ownership and lifetime rules, RAII, const, errors, headers, warnings as errors, sanitizers, clang-tidy and clang-format closing commands. Load when starting any C++ task, before the sibling matching the files you touch."
commit_lint: rules/lint.yml
applyTo: '**/*.cpp,**/*.cc,**/*.h,**/*.hpp,**/CMakeLists.txt'
tags: [cpp, backend, standards, runbook, entrypoint]
---

# C++ Project

This is the root skill for a C++20 project built with CMake. Load it first, then load the sibling that matches the files you will touch. Examples use an app named `pilot`, a bot that plays a turn-based host game through a plugin.

## Target map

| Target | Folder | Holds |
|---|---|---|
| `pilot_core` | `core/` | Domain values, port interfaces and every decision. Links the standard library alone |
| `pilot_core_tests` | `core/tests/` | GoogleTest suite over the core, with fake ports |
| `pilot_plugin` | `plugin/` | The adapter the host loads: host types in, core values out, composition root |
| a tool host | `tools/<name>/` | A command line or replay host over the same core, when one is needed |

A feature lands in `pilot_core` first, with its tests. An adapter changes only to feed the feature its inputs and carry out its commands.

## Sibling skills

- Targets, feature files, domain values and errors: {{ skill_link("cpp-architecture") }}
- Ports, interfaces versus templates and the composition root: {{ skill_link("cpp-ports") }}
- GoogleTest, fakes and the fast loop: {{ skill_link("cpp-testing") }}
- CMake targets, presets, ccache and container builds: {{ skill_link("cpp-cmake") }}
- Threads, locks and host callbacks: {{ skill_link("cpp-concurrency") }}
- A shared library a host program loads: {{ skill_link("cpp-plugin") }}

When two rules conflict, the more specific sibling wins within its domain.

## Ownership and lifetime

- Own every resource through an object whose destructor frees it: a container, `std::unique_ptr`, a file stream, a lock guard. Write `std::make_unique` where a heap object is needed. `new` and `delete` appear nowhere else.
- Hold members by value. Use `std::unique_ptr<T>` for one owner of a polymorphic object. Use `std::shared_ptr` only when two owners end at times neither controls.
- Read `T&` as "borrowed and present" and `T*` as "borrowed and maybe null". Neither form ever owns.
- A reference, pointer, `std::string_view` or `std::span` must not outlive its target. Return owned values from functions. Store owned values in members.
- Follow the rule of zero. A class of value and RAII members declares no destructor, copy or move. A polymorphic base declares `virtual ~Base() = default;`.

## Values and types

- Pass a cheap type by value: scalars, enums, `std::string_view`, `std::span`, a struct of two or three scalars. Pass any other input by `const T&`. Take a parameter by value and `std::move` it when the function stores it.
- Return results. An out parameter becomes a returned struct or a `std::optional`.
- Mark every member function that changes nothing `const`. Mark every local that is not reassigned `const`. Write compile-time constants as `constexpr`.
- Initialize every variable where it is declared. Build aggregates with designated initializers: `Tile{.x = 3, .y = 4}`.
- Model a missing value with `std::optional<T>`. Model "one of several shapes" with `std::variant` and read it with `std::visit` or `std::get_if`.
- Write `enum class`. A `switch` on your own enum lists every enumerator and has no `default`, so `-Wswitch` fails the build at each site a new enumerator must reach.
- Put `[[nodiscard]]` on a function whose result says whether it worked.
- Cast with `static_cast`. `reinterpret_cast` and `const_cast` belong at a host boundary alone.
- Use `std::int64_t` for amounts that can pass two billion. Compare signed with unsigned through `std::ssize` or `std::cmp_less`.

## Errors

- Return an expected failure as a value: a refused command, a bad input, a missing record. Use `std::optional`, a `[[nodiscard]] bool`, or a result struct that names the reason.
- Throw for a broken invariant and for an adapter failure the caller cannot handle on the spot. Catch at the boundary that can answer it: the plugin callback, `main`, a test.
- An exception never crosses into a host program or a C entry point. {{ skill_link("cpp-plugin") }} holds the barrier.

## Undefined behaviour

An out-of-range index, signed overflow, a dangling reference and a data race each compile and then fail at random. The compiler does not catch them. The sanitizer presets in {{ skill_link("cpp-cmake") }} do, so the test suite runs under AddressSanitizer and UndefinedBehaviorSanitizer before a change is done.

## Headers

- Start every header with `#pragma once`.
- Put a target's public headers under `include/pilot/` and include them as `"pilot/sight.h"`. Keep private helpers in an anonymous namespace in the `.cpp`.
- Include what you use. A forward declaration replaces an include when the header names a type by pointer or reference alone.
- Write one project namespace. Keep `using namespace` out of headers.
- Write library output through a logging port or the host's logger. `std::cout` belongs in a tool's `main` alone.

## Toolchain rules

- Build as C++20 with compiler extensions off.
- Compile your own targets with warnings as errors. A host's or a third party's headers come in as `SYSTEM` includes, so their warnings stay out of the build.
- Keep clang-tidy at zero findings and clang-format at zero diffs. Fix a finding in the code. A `NOLINT(check-name)` sits on one line, and only where a host interface forces the shape.
- Code that lives beside a host's code base takes the host's `.clang-format`. A standalone project takes the one in the reference below.

The warning flags, `.clang-tidy` and `.clang-format` are in [references/toolchain.md](references/toolchain.md). Copy from there when starting a project, adding a target, or when a check names a rule you need to look up.

## Closing commands

Run these from the repository root before reporting a change done. Each must exit 0. A repository that builds in a container runs each one through its container command from {{ skill_link("cpp-cmake") }}.

```bash
cmake --workflow --preset dev
cmake --workflow --preset asan
git ls-files '*.cpp' '*.h' | xargs clang-format --dry-run --Werror
run-clang-tidy -p build/dev -quiet
```

A workflow preset configures, builds and runs the tests in one command. `clang-format -i` rewrites the files when the format check fails.
