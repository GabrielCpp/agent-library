# Toolchain files

`farrier scaffold cpp-project` writes `.gitignore`, `.clang-format` and `.clang-tidy` with the content below.

## Warning flags

Set them on each of your own targets with `PRIVATE`, never through `CMAKE_CXX_FLAGS` or `add_compile_options`.

```cmake
set(PILOT_WARNINGS
	-Wall -Wextra -Wpedantic
	-Wshadow -Wnon-virtual-dtor -Woverloaded-virtual -Wold-style-cast
	-Wconversion -Wsign-conversion -Wdouble-promotion
	-Wnull-dereference -Wimplicit-fallthrough -Wformat=2
	-Werror
)
target_compile_options(pilot_core PRIVATE ${PILOT_WARNINGS})
```

- `-Wconversion` and `-Wsign-conversion` catch the narrowing that turns a large amount negative. Fix each with a `static_cast` that names the intended type, or with a wider type.
- An existing target that has never had the full set gains it one flag at a time, each landing at zero warnings in its own commit.
- Host headers arrive with `target_include_directories(pilot_plugin SYSTEM PRIVATE ...)` or through an imported target, which CMake marks `SYSTEM` already.

## `.clang-tidy`

```yaml
Checks: >
  -*,
  bugprone-*,
  clang-analyzer-*,
  concurrency-*,
  cppcoreguidelines-*,
  misc-*,
  modernize-*,
  performance-*,
  readability-*,
  -bugprone-easily-swappable-parameters,
  -cppcoreguidelines-avoid-magic-numbers,
  -readability-magic-numbers,
  -cppcoreguidelines-avoid-const-or-ref-data-members,
  -misc-non-private-member-variables-in-classes,
  -modernize-use-trailing-return-type,
  -readability-identifier-length
WarningsAsErrors: '*'
HeaderFilterRegex: '/(include|src|tests)/'
FormatStyle: file
```

- The disabled checks fight the rules in the root skill. A service holds its ports by reference, so `avoid-const-or-ref-data-members` is off. Domain values are plain aggregates, so `non-private-member-variables-in-classes` is off.
- clang-tidy reads `compile_commands.json` from the build folder. The `dev` preset writes it.

## `.clang-format`

```yaml
BasedOnStyle: LLVM
IndentWidth: 4
TabWidth: 4
UseTab: Never
ColumnLimit: 110
BreakBeforeBraces: Allman
AllowShortFunctionsOnASingleLine: Inline
PointerAlignment: Left
IncludeBlocks: Regroup
IncludeCategories:
  - Regex: '^"'
    Priority: 1
  - Regex: '^<gtest/'
    Priority: 2
  - Regex: '^<'
    Priority: 3
```

`IncludeBlocks: Regroup` sorts the project's own headers first, then GoogleTest, then the standard library. A file's own header stays at the top because clang-format keeps a main include in first place.

## `.gitignore`

```text
build/
build-*/
.cache/
.ccache/
CMakeUserPresets.json
compile_commands.json
```
