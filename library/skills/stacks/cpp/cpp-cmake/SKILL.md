---
name: cpp-cmake
description: "CMake for C++ projects: targets with usage requirements, PUBLIC versus PRIVATE, explicit source lists, presets for dev, sanitizer and release builds, ccache, compile_commands.json, pinned dependencies, building and running in a container, adding a target into a host's build. Load when editing a CMakeLists.txt, presets or Dockerfile, adding a target or dependency, or a configure or build fails."
applyTo: '**/CMakeLists.txt,**/*.cmake,**/CMakePresets.json,**/Dockerfile'
tags: [cpp, backend, infra, runbook]
---

# CMake

This skill states how a C++ project's build is declared and run. The target map is in {{ skill_link("cpp") }}.

## Targets

```cmake
cmake_minimum_required(VERSION 3.25)
project(pilot_core LANGUAGES CXX)

add_library(pilot_core STATIC
	src/sight.cpp
	src/intent.cpp
)
target_include_directories(pilot_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_compile_features(pilot_core PUBLIC cxx_std_20)
set_target_properties(pilot_core PROPERTIES CXX_EXTENSIONS OFF POSITION_INDEPENDENT_CODE ON)
target_compile_options(pilot_core PRIVATE ${PILOT_WARNINGS})

if(PROJECT_IS_TOP_LEVEL)
	enable_testing()
	add_subdirectory(tests)
endif()
```

- Declare everything on a target with `target_*` commands. `include_directories`, `add_compile_options`, `link_libraries` and edits to `CMAKE_CXX_FLAGS` reach every target in the tree, the host's and third parties' included.
- Mark a requirement `PUBLIC` when a consumer needs it to compile against your headers. Mark it `PRIVATE` when only your sources need it. Warnings are always `PRIVATE`.
- List each source file by name. A new `.cpp` is a new line in the list. `file(GLOB)` misses a new file until the next configure.
- Give a static library that a shared library links `POSITION_INDEPENDENT_CODE ON`.
- Build tests only when the project is top level. A host that adds the core then compiles the core alone.

## Presets

- Commit a `CMakePresets.json` with a `dev`, an `asan`, a `tsan` and a `release` configure preset, and a workflow preset for each. Keep machine paths in `CMakeUserPresets.json`, which git ignores.
- Use the Ninja generator. Turn on `CMAKE_EXPORT_COMPILE_COMMANDS`, so clang-tidy and editors see the real flags.
- Give each preset its own build folder under `build/`. A sanitizer build never shares objects with a plain one.
- Run `cmake --workflow --preset dev` to configure, build and test in one command.

The full presets file is in [references/presets.md](references/presets.md). Copy it when starting a project or adding a sanitizer build.

## Dependencies

- Take a system package through `find_package` and link its imported target, such as `GTest::gtest_main` or `TBB::tbb`.
- Take any other dependency through `FetchContent` with a fixed `GIT_TAG` commit or a `URL` with `URL_HASH`. A branch name moves under the build.
- A dependency the host already ships comes from the host. Two copies of one library in one process break at run time.

## ccache

- Set `CMAKE_CXX_COMPILER_LAUNCHER` to `ccache` in the configure preset.
- In a container, set `CCACHE_DIR` to a folder inside the mounted repository, such as `.ccache/`. The cache then survives each `docker run --rm`.
- `ccache -s` shows the hit rate. A rate near zero after a rebuild means the compiler path or the flags changed between runs.

## Building in a container

When the host machine lacks the libraries, one image carries the toolchain, and every configure, build, test and run goes through it.

```bash
docker build -t pilot-build docker/
docker run --rm -u "$(id -u):$(id -g)" -e CCACHE_DIR=/work/.ccache \
  -v "$PWD:/work" -w /work pilot-build cmake --workflow --preset dev
```

- Run as your own user with `-u`, so the build folders stay yours.
- Mount the repository at the same container path every time. CMake writes absolute paths into the cache, so a build folder works only under the paths it was configured with.
- Mount sources the build only reads with `:ro`.
- Keep the image recipe in the repository. A change to the image is a change to the build and lands as a commit.
- Debug a crash in the same image, under `gdb -batch -ex run -ex 'thread apply all bt' --args <program>`. A `RelWithDebInfo` build keeps the symbols.

## Building inside a host's tree

- A plugin that the host's build compiles enters through `add_subdirectory(<plugin dir> <binary dir>)`. The binary folder is explicit, because the source sits outside the host's tree.
- The plugin's list may call the host's CMake functions. The core's list never does, so the core still configures alone.
- The plugin adds the core with `add_subdirectory(../core ${CMAKE_BINARY_DIR}/pilot-core)`.
- Build one target with `cmake --build <dir> --target pilot_plugin`. A whole host build takes far longer.

## Closing check

```bash
cmake --preset dev --fresh
cmake --workflow --preset dev
```

The fresh configure prints no CMake warning. The workflow exits 0. Then run the closing commands in {{ skill_link("cpp") }}.
