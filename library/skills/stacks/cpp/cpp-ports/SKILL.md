---
name: cpp-ports
description: "C++ ports and wiring: abstract-class ports, virtual interfaces versus concept-constrained templates, who owns an adapter and how long a borrowed port lives, the composition root, injected clock and random seed, config. Load when adding a port, service or adapter, wiring a host, choosing virtual or template, or a test needs a fake."
applyTo: '**/include/**/game.h,**/include/**/ports.h'
tags: [cpp, backend, standards]
---

# Ports and Wiring

The port and composition root contract is {{ skill_link("hexagonal-architecture") }}. This skill states how it is wired in C++. C++ wires by hand: a constructor or a call takes its dependencies, and one place per host builds the graph. A missing dependency fails the build.

## Ports

```cpp
class View
{
public:
	virtual ~View() = default;

	[[nodiscard]] virtual int day() const = 0;
	[[nodiscard]] virtual std::vector<Hero> heroes() const = 0;
	[[nodiscard]] virtual std::optional<double> daysTo(ObjectId hero, Tile to) const = 0;
};

class Commands
{
public:
	virtual ~Commands() = default;

	virtual MoveResult moveToward(ObjectId hero, Tile to) = 0;
	[[nodiscard]] virtual bool build(ObjectId town, int building) = 0;
};

class Game : public View, public Commands
{
};
```

- Declare a port as an abstract class in the core's public headers. Name it for what the domain needs, never for the host behind it.
- Split what the core reads from what it does. A decision that only reads takes `const View&`, and the compiler proves it issues no command.
- Mark every query `const`. Return core values by value, never a reference into the adapter's storage.
- Give the base a virtual destructor and no data members.
- Put time, randomness, the network and the host behind ports.

## Virtual or template

| Need | Form |
|---|---|
| A dependency chosen at startup, or a host boundary | A virtual port |
| A fake in tests for a dependency of that kind | The same virtual port |
| A callable stored for later | `std::function<Sig>` |
| A callable used during the call alone | A template parameter constrained by `std::invocable` |
| A small function called millions of times in an inner loop, measured hot | A template constrained by a concept |

- Start with a virtual port. A virtual call costs nanoseconds, and a call into a host costs far more.
- Move to a template only when a profile names the call. The template then lives in a header and every caller recompiles on each change.

## Who owns what

```cpp
class Kingdom
{
public:
	explicit Kingdom(const Books& books);

	TurnReport takeTurn(Game& game);

private:
	const Books& books_;
	Memory memory_;
};
```

- Pass a port into the call that uses it when the port is only valid during that call. A host callback context is the usual case. `takeTurn(Game& game)` then cannot keep a dangling port.
- Hold a port as a reference member only when its owner outlives the holder by construction. The composition root is that owner.
- The composition root owns each adapter by value or by `std::unique_ptr`. It declares the adapters before the services that borrow them, so C++ destroys the services first.
- Keep services out of globals, `static` locals and singletons. A test then builds a fresh graph each time.

## Composition root

```cpp
class PilotPlugin : public host::GameInterface
{
public:
	void onTurnStart(host::Callback& callback) override
	{
		HostGame game(callback, log_);
		const TurnReport report = kingdom_.takeTurn(game);
		log_.turn(report);
	}

private:
	HostLog log_;
	Books books_ = Books::defaults();
	pilot::Kingdom kingdom_{books_};
};
```

- Write one composition root per host. It is the only code in the host that names a concrete adapter.
- In a plugin, the object the host creates is the root. {{ skill_link("cpp-plugin") }} covers the entry point that creates it.
- In a tool, `main` is the root.

## Clock and randomness

- Read the time through a port the root fills: `day()` from the host, or a `Clock` with `now()`.
- Take randomness as an engine reference or a seed: `Plan decide(const View& view, std::mt19937& rng)`. The root seeds it once and logs the seed, so a run can be replayed.
- `std::random_device`, `std::rand` and `std::chrono::system_clock::now()` appear in the root alone.

## Config

- Read config once, in the root, into a struct of values. A core function receives the struct or one field of it.
- A tuning table the core reads is a value too. Pass it in at construction, so a test runs with its own table.
- Name the setting and the bad value in the error the root reports.

## Fakes

- Write one fake per port in `core/tests/`. A fake is a working in-memory version that keeps the state the port reports and applies the commands it receives.
- A test builds the real service over fakes with the same constructor the root calls. {{ skill_link("cpp-testing") }} shows the fakes and the fixtures.

## Closing check

```bash
grep -rn 'HostGame\|HostLog' --include='*.cpp' --include='*.h' . | grep -v '^./plugin/'
```

Replace the names with the repository's concrete adapters. The output is empty, because only the plugin names an adapter. Then run the closing commands in {{ skill_link("cpp") }}.
