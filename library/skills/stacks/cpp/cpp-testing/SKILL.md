---
name: cpp-testing
description: "C++ tests with GoogleTest: core tests that run in seconds without the host, scripted fakes built from text fixtures, ASSERT versus EXPECT, whole-value comparison, seeds instead of clocks, sanitizer runs, ctest wiring. Load when adding or changing a test, fake or fixture, a test is slow or flaky, or choosing a proving test."
commit_lint: rules/lint.yml
applyTo: '**/tests/**/*.cpp,**/tests/**/*.h,**/test_*.cpp,**/*_test.cpp'
tags: [cpp, backend, tests]
---

# Testing

The methodology is {{ skill_link("testing-design") }}. This skill states where each test lives in a C++ project and how it is written with GoogleTest.

## Where a test goes

| Test | Location | Proves |
|---|---|---|
| Core | `core/tests/test_<feature>.cpp` | A rule of the domain, over fake ports |
| Fake | `core/tests/<fake>.h` and `.cpp` | Nothing alone. It stands in for the host |
| Scenario | `core/tests/test_<feature>.cpp`, over several days or turns | A sequence of decisions reaches the intended state |
| Adapter | A tool or plugin test target, when the host links without running | One conversion from a host type, on a host object built in the test |
| End to end | A script that runs the real host | The plugin loads, plays and scores, in a measured run |

- The core suite links `pilot_core` and GoogleTest alone. It runs in seconds, so it runs after every edit.
- The end-to-end run costs minutes. It judges a finished change. A rule it finds broken comes back as a core test that fails first.

## A core test

```cpp
#include "scripted_game.h"
#include "pilot/sight.h"

#include <gtest/gtest.h>

using namespace pilot;

TEST(Sight, ThreeRoomsJoinedByTwoGuards)
{
	ScriptedGame game({
		"###############",
		"#g.....w......#",
		"#...1.....2...#",
		"#......H.....c#",
		"###############",
	});

	const Land land = survey(game);

	ASSERT_EQ(land.territories.size(), 3u);
	const ObjectId small = game.idAt({4, 2, 0});
	ASSERT_NE(land.gate(small), nullptr);
	EXPECT_EQ(land.gate(small)->territories, (std::vector<int>{0, 1}));
	EXPECT_EQ(land.territoryAt({99, 0, 0}), -1);
}
```

- Name the suite after the feature and the test as a sentence about behaviour in CamelCase. The name is the failure message.
- Use `ASSERT_` where a failure would make the next line crash: a size before an index, a pointer before a dereference. Use `EXPECT_` everywhere else, so one run shows every broken expectation.
- Compare whole values with `EXPECT_EQ`. Wrap a braced initializer in parentheses, as the macro splits on commas. Give each domain type `operator==` and an `operator<<` or `PrintTo`, so a failure prints both sides.
- Compare a `double` with `EXPECT_DOUBLE_EQ`, or with `EXPECT_NEAR` and a tolerance that names the unit.
- Assert on the outcome: the state the fake now reports, the report the core returned. A test that asserts on the order of calls breaks on every refactor.

## Scripted fakes

- Build the fake from a fixture a reader can see: rows of text for a map, a table of values for a market. The test then shows its whole world in the first lines.
- Implement every method of the port. A query answers from the fake's state. A command checks the same rules the host applies, then changes the state.
- Record each command the fake received in a list the test can read. Assert on it only when the command itself is the behaviour under test.
- Add an `endDay()` or `advance()` the test calls between turns. A scenario test then plays several turns with a short helper.

The layout of a scripted fake, its legend and the play helper are in [references/scripted-fake.md](references/scripted-fake.md). Read it when writing the first fake of a port or adding a symbol to a fixture.

## Determinism

- Seed every random engine with a fixed number in the test.
- Advance time through the fake. Never sleep in a test, for any reason. A fake never sleeps to act slow: it waits on a latch the test releases, or it reads the fake clock.
- Test a decision on one thread. A threaded handoff gets its own test, run under ThreadSanitizer, as {{ skill_link("cpp-concurrency") }} states.
- Keep tests independent of order. Each test builds its own fake and its own service.

## Tables of cases

```cpp
struct PriceCase
{
	int stock = 0;
	int price = 0;
};

class Market : public testing::TestWithParam<PriceCase>
{
};

TEST_P(Market, PriceFallsAsStockRises)
{
	const PriceCase c = GetParam();
	EXPECT_EQ(priceFor(c.stock), c.price);
}

INSTANTIATE_TEST_SUITE_P(Stock, Market, testing::Values(PriceCase{0, 100}, PriceCase{10, 80}));
```

Use `TEST_P` when one behaviour holds over a table of inputs. A loop inside one test with `SCOPED_TRACE` serves a short table too.

## Wiring

```cmake
include(GoogleTest)
add_executable(pilot_core_tests tests/scripted_game.cpp tests/test_sight.cpp)
target_link_libraries(pilot_core_tests PRIVATE pilot_core GTest::gtest_main)
target_compile_options(pilot_core_tests PRIVATE ${PILOT_WARNINGS})
gtest_discover_tests(pilot_core_tests)
```

- Build the tests only when the core is the top-level project, so a host that adds the core builds no tests.
- `gtest_discover_tests` lets `ctest` list and run each test by name.
- The tests compile with the same warnings as the core.

## Closing check

```bash
ctest --preset dev --output-on-failure
ctest --preset dev -R 'Sight\.'
ctest --preset asan --output-on-failure
```

The first runs every test. The second runs one suite, which is the fast loop while writing a test. The third runs the suite under AddressSanitizer and UndefinedBehaviorSanitizer. Then run the closing commands in {{ skill_link("cpp") }}.
