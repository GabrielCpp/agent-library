# Scripted fake

A scripted fake implements a port over a world the test writes as text. This file shows its shape for a `Game` port over a tile map.

## Legend

| Symbol | Means |
|---|---|
| `#` | Rock, never passable |
| `.` | Open ground |
| `H` | Our hero |
| `1` to `9` | A guard, worth that many thousands of strength |
| `g`, `w`, `c` | A prize: gold, wood, a chest |
| `t` | Our town |

Add a symbol to the legend and to the parser in the same change. A fixture with an unknown symbol fails the test at construction.

## Header

```cpp
#pragma once

#include "pilot/game.h"

#include <map>
#include <string>
#include <vector>

namespace pilot
{

struct ScriptedOptions
{
	int sight = 5;
	Resources purse{};
};

class ScriptedGame : public Game
{
public:
	explicit ScriptedGame(std::vector<std::string> rows, ScriptedOptions options = {});

	[[nodiscard]] ObjectId idAt(Tile at) const;
	void endDay();

	[[nodiscard]] const std::vector<std::string>& commands() const;

	[[nodiscard]] Tile mapSize() const override;
	[[nodiscard]] TileView tile(Tile at) const override;
	[[nodiscard]] int day() const override;
	[[nodiscard]] std::vector<Hero> heroes() const override;

	MoveResult moveToward(ObjectId hero, Tile to) override;
	[[nodiscard]] bool build(ObjectId town, int building) override;

private:
	std::vector<std::string> rows_;
	ScriptedOptions options_;
	std::map<ObjectId, Hero> heroes_;
	std::vector<std::string> commands_;
	int day_ = 1;
};

}
```

## Rules

- The constructor parses the rows once and assigns ids in reading order. `idAt` lets a test name an object by where it stands.
- A query answers from the parsed state alone. Fog follows `options.sight`, so a test of exploration sets a short sight.
- `moveToward` walks the shortest open path, stops at a guard, and spends moves at the cost the host charges. The fake keeps the host's rule, so a plan that works in the fake works in the game.
- `endDay` restores moves, adds income and advances `day()`.
- `commands()` lists what the core asked for, as short strings such as `"move 3 -> 7,2"`. A test reads it only when the command is the behaviour.

## Play helper

```cpp
inline std::vector<TurnReport> play(Kingdom& kingdom, ScriptedGame& game, int days)
{
	std::vector<TurnReport> reports;
	for(int d = 0; d < days; ++d)
	{
		reports.push_back(kingdom.takeTurn(game));
		game.endDay();
	}
	return reports;
}
```

A scenario test plays several days with it and then asserts on the reports and on the fake's state.
