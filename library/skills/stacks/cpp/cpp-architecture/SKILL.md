---
name: cpp-architecture
description: "C++ project architecture: a core library that links nothing but the standard library, adapter and host targets, feature header and source pairs, domain value types, error values, host-type conversion at the boundary. Load when adding a target, feature file, domain type or error case, or deciding where code belongs."
applyTo: '**/include/**/*.h,**/include/**/*.hpp,**/CMakeLists.txt'
tags: [cpp, backend, standards]
---

# Architecture

The generic contracts are {{ skill_link("hexagonal-architecture") }} and {{ skill_link("code-structure") }}. This skill states how they land in a C++ project. The target map is in {{ skill_link("cpp") }}.

## Dependency direction

| Target | May link | Carries |
|---|---|---|
| `pilot_core` | The standard library, and a header-only value library when one earns it | The domain, the ports and every decision |
| `pilot_core_tests` | `pilot_core`, GoogleTest | Proof of the decisions over fake ports |
| `pilot_plugin` | `pilot_core`, the host's libraries | The adapter and the composition root |
| a tool host | `pilot_core`, its own libraries | One more surface over the same core |

- The target is the layer boundary. `target_link_libraries` names what a target may use, so the CMake list is the rule.
- Keep the host's headers, its containers, its thread pool and its logging out of `pilot_core`. A host type in a core header drags the whole host into every test.
- A host target never links another host target.
- The core's `CMakeLists.txt` configures as a project of its own. That standalone build is the proof that the core needs no host.

## Feature files

The core groups code by feature. Each feature is one public header and one source file.

```text
core/
  CMakeLists.txt
  include/pilot/
    types.h
    game.h
    sight.h
  src/
    sight.cpp
  tests/
    test_sight.cpp
```

```cpp
#pragma once

#include "pilot/game.h"
#include "pilot/types.h"

#include <vector>

namespace pilot
{

struct Territory
{
	std::vector<ObjectId> prizes;
	std::vector<ObjectId> gates;
};

struct Land
{
	std::vector<Territory> territories;

	[[nodiscard]] int territoryAt(Tile at) const;
};

[[nodiscard]] Land survey(const View& view);

}
```

- The header holds the types and functions another feature or the adapter calls. Every other helper sits in an anonymous namespace in the `.cpp`.
- `types.h` holds the values every feature shares. `game.h` holds the ports. A feature includes another feature through its public header.
- A feature header that outgrows one screen of declarations splits by concept into two features.

## Domain values

```cpp
enum class ObjectId : std::int32_t
{
};

struct Tile
{
	int x = 0;
	int y = 0;
	int level = 0;

	bool operator==(const Tile&) const = default;
};

struct Hero
{
	ObjectId id{};
	Tile at;
	std::int64_t strength = 0;
	double movesLeft = 0;

	bool operator==(const Hero&) const = default;
};
```

- Write a domain value as a plain aggregate of value members, with defaults on every member. Default `operator==`, so tests compare whole values.
- Give an identifier its own `enum class` with a fixed underlying type. A hero id then cannot pass where a town id is expected.
- Wrap a value with a rule in a class with a private member and a `static std::optional<Self> parse(...)`. Code that holds the type holds a valid value.
- A decision is a function over a port and values, returning values: `Plan decide(const View& view)`. It keeps no hidden state between calls, so a test replays it.

## Errors

```cpp
enum class Refusal
{
	NoGold,
	NoPath,
	AlreadyOwned,
};

struct Purchase
{
	std::optional<Refusal> refused;
	int bought = 0;
};
```

- Name each expected failure as an enumerator. Each one is a case a caller answers differently.
- Return the outcome as a value that carries the reason. A caller cannot ignore a `[[nodiscard]]` result without a warning.
- An adapter turns a host error code or exception into the core's refusal in one helper per kind of call.

## Adapters

```cpp
pilot::Hero HostGame::toHero(const host::Hero& source) const
{
	return pilot::Hero{
		.id = pilot::ObjectId{source.id()},
		.at = toTile(source.position()),
		.strength = static_cast<std::int64_t>(source.armyStrength()),
		.movesLeft = static_cast<double>(source.movePoints()) / tileCost,
	};
}
```

- Convert a host object into a core value at the boundary, with one conversion function per type. The core never sees a host pointer.
- Keep decision logic out of the adapter. A branch that chooses between two actions belongs in the core, where a test can reach it.
- A host rule the core must respect, such as a cost formula, enters the core as a value the adapter reads from the host. The core then never copies a host formula that can drift.

## Closing check

```bash
cmake -S core -B build/core-alone -G Ninja && cmake --build build/core-alone
grep -rn '#include' core/include core/src | grep -v -E '"pilot/|<[a-z_]+(\.h)?>'
```

The first command builds the core as its own project. The second prints nothing. Then run the closing commands in {{ skill_link("cpp") }}.
