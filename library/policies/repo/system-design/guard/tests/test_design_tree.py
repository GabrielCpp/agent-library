"""What the design tree parser extracts, and which trees it refuses."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "design_tree.py"


SHAPE = "```mermaid\nflowchart LR\n    Operator --> Run\n```\n\n## Parts\n\nOne process.\n\n## Interfaces\n\nNone beyond the rows above.\n\n## How it works\n\n1. It runs.\n\n## Feature\n\nIts records.\n"


def page(name: str, statement: str, body: str = "") -> str:
    return (
        f"# {name}\n\n{statement}\n\n"
        f"## Never knows\n\nThe code.\n{body}\n## Why\n\nProse the vocabulary skips: budget, advisor.\n"
        f"\n{SHAPE}"
    )


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True, check=False)


SYSTEM_INDEX = "# Ostler\n\nWhat plays a book.\n\n- [Play](play.md): one run of an element. Read it when a play failed.\n"


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "system-design"
    (root / "ostler").mkdir(parents=True)
    (root / "index.md").write_text(page("Index", "The product.", "\n## Lexicon\n\n- **Story**: one piece of work.\n"), encoding="utf-8")
    (root / "ostler.md").write_text(
        page("Ostler", "Plays books.", "\n## Flow\n\n- plays each **book element** through a [Play](ostler/play.md).\n\n"
             "## Lexicon\n\n- **Book Element**: one behaviour the book states.\n\n"
             "## Interfaces\n\n| From, to | What crosses | Stated on |\n| --- | --- | --- |\n"
             "| operator to play | one element | [Play](ostler/play.md) |\n"),
        encoding="utf-8",
    )
    (root / "ostler" / "play.md").write_text(
        page("Play", "One run of an element.", "\n## Lexicon\n\n- **Dry Play**: a play that touches no surface.\n"),
        encoding="utf-8",
    )
    (root / "ostler" / "index.md").write_text(SYSTEM_INDEX, encoding="utf-8")
    return root


def findings(tree: Path) -> str:
    done = run("check", str(tree))
    assert done.returncode == 1
    return done.stdout


def test_a_well_formed_tree_checks_clean(tree: Path) -> None:
    done = run("check", str(tree))
    assert (done.returncode, done.stdout.strip()) == (0, "ok: 3 pages")


def test_dump_extracts_each_page(tree: Path) -> None:
    pages = json.loads(run("dump", str(tree)).stdout)
    assert sorted(pages) == ["index", "ostler", "ostler/play"]
    assert set(pages["ostler"]["links"]) == {"ostler/play"}
    assert [row[1] for row in pages["ostler"]["interfaces"]] == [["ostler/play"]]
    assert pages["ostler/play"]["lexicon"] == {"Dry Play": "a play that touches no surface."}


def test_the_outline_follows_the_links(tree: Path) -> None:
    assert run("outline", str(tree)).stdout.splitlines()[-2:] == ["Ostler: Plays books.", "  Play: One run of an element."]


def test_a_system_speaks_its_pages_and_the_index_and_no_prose(tree: Path) -> None:
    (tree / "farrier.md").write_text(page("Farrier", "Installs.", "\n## Lexicon\n\n- **Pack**: skills.\n"), encoding="utf-8")
    ostler = ["book", "dry", "element", "index", "ostler", "play", "story"]
    assert run("words", str(tree), "ostler/play").stdout.split() == ostler
    assert run("words", str(tree), "ostler").stdout.split() == ostler
    assert run("words", str(tree), "farrier").stdout.split() == ["farrier", "index", "pack", "story"]


INDEX = "# Proof\n\nWhat a play leaves behind.\n\n- [Film](film.md): a video of a play. Read it when a play failed and its report is not enough.\n"


def grouped(tree: Path, parts: str, index: str = INDEX) -> None:
    (tree / "ostler" / "proof").mkdir()
    (tree / "ostler" / "proof" / "film.md").write_text(page("Film", "A video of a play."), encoding="utf-8")
    (tree / "ostler" / "proof" / "index.md").write_text(index, encoding="utf-8")
    (tree / "ostler" / "index.md").write_text(SYSTEM_INDEX + "- [Proof](proof/index.md): what a play leaves behind. Read it when a play failed.\n", encoding="utf-8")
    text = (tree / "ostler.md").read_text(encoding="utf-8")
    text = text.replace("| operator to play | one element | [Play](ostler/play.md) |", "| operator to play | one element | [Play](ostler/play.md) |\n| play to film | frames | [Film](ostler/proof/film.md) |")
    (tree / "ostler.md").write_text(text.replace("## Parts\n\nOne process.\n", f"## Parts\n\nOne process.\n\n{parts}"), encoding="utf-8")


def test_a_group_folder_named_under_parts_checks_clean(tree: Path) -> None:
    grouped(tree, "### Proof\n\nWhat a play leaves behind.\n\n- [Film](ostler/proof/film.md): a video.\n")
    done = run("check", str(tree))
    assert (done.returncode, done.stdout.strip()) == (0, "ok: 4 pages")
    assert json.loads(run("dump", str(tree)).stdout)["ostler"]["groups"] == {"proof": ["ostler/proof/film"]}
    assert run("words", str(tree), "ostler/proof/film").stdout.split() == ["book", "dry", "element", "film", "index", "ostler", "play", "story"]


@pytest.mark.parametrize(
    ("parts", "finding"),
    [
        ("- [Film](ostler/proof/film.md): a video.\n", "ostler/proof/film.md: the folder `proof/` has no `###` heading under `## Parts` of `ostler.md`"),
        ("### Proof\n\nNothing linked. See [Film](ostler/proof/film.md) below.\n\n### Other\n\n- [Play](ostler/play.md)\n", "ostler.md: `ostler/play.md` is listed under the group `other` and lives outside `ostler/other/`"),
        ("### Proof\n\nNo link here.\n\n### Other\n\n- [Film](ostler/proof/film.md)\n", "ostler/proof/film.md: `ostler.md` links it under no `###` heading of its folder `proof/`"),
    ],
)
def test_a_group_folder_parts_does_not_match_is_refused(tree: Path, parts: str, finding: str) -> None:
    grouped(tree, parts)
    assert finding in findings(tree)


@pytest.mark.parametrize(
    ("index", "finding"),
    [
        ("# Evidence\n\nWhat a play leaves behind.\n\n- [Film](film.md): a video. Read it when a play failed.\n", "ostler/proof/index.md: its `#` heading is the folder's name, the system's or the one `## Parts` gives the group"),
        ("# Proof\n\n- [Film](film.md): a video. Read it when a play failed.\n", "ostler/proof/index.md: the line under the heading says what the folder groups"),
        ("# Proof\n\nWhat a play leaves behind.\n", "ostler/proof/index.md: `film.md` has no line `- [Name](film.md): what it is. Read it when ...`"),
        ("# Proof\n\nWhat a play leaves behind.\n\n- [Film](film.md): a video of a play.\n", "ostler/proof/index.md: the line of `film.md` says `Read it when ...`, so a reader picks a page before opening one"),
        (INDEX + "- [Sound](sound.md): a track. Read it when a play is silent.\n", "ostler/proof/index.md: `sound.md` is no page, group or manual of the folder"),
    ],
)
def test_a_group_index_that_does_not_guide_the_reader_is_refused(tree: Path, index: str, finding: str) -> None:
    grouped(tree, "### Proof\n\nWhat a play leaves behind.\n\n- [Film](ostler/proof/film.md): a video.\n", index)
    assert finding in findings(tree)


def test_a_group_folder_with_no_index_is_refused(tree: Path) -> None:
    grouped(tree, "### Proof\n\nWhat a play leaves behind.\n\n- [Film](ostler/proof/film.md): a video.\n")
    (tree / "ostler" / "proof" / "index.md").unlink()
    assert "ostler/proof/index.md: a folder holds an index that says what it groups and when to read each page" in findings(tree)


def test_a_system_index_that_skips_a_group_is_refused(tree: Path) -> None:
    grouped(tree, "### Proof\n\nWhat a play leaves behind.\n\n- [Film](ostler/proof/film.md): a video.\n")
    (tree / "ostler" / "index.md").write_text(SYSTEM_INDEX, encoding="utf-8")
    assert "ostler/index.md: `proof/index.md` has no line `- [Name](proof/index.md): what it is. Read it when ...`" in findings(tree)


def test_a_system_folder_with_no_index_is_refused(tree: Path) -> None:
    (tree / "ostler" / "index.md").unlink()
    assert "ostler/index.md: a folder holds an index that says what it groups and when to read each page" in findings(tree)


def test_a_system_index_may_name_a_manual(tree: Path) -> None:
    (tree / "ostler" / "manuals").mkdir()
    (tree / "ostler" / "manuals" / "plays.md").write_text("# plays\n", encoding="utf-8")
    (tree / "ostler" / "index.md").write_text(SYSTEM_INDEX + "- [Plays](manuals/plays.md): how to play a book. Read it when you play your first one.\n", encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


def test_a_folder_inside_a_group_is_refused(tree: Path) -> None:
    (tree / "ostler" / "proof" / "deep").mkdir(parents=True)
    (tree / "ostler" / "proof" / "deep" / "film.md").write_text(page("Film", "A video of a play."), encoding="utf-8")
    assert "a concept page sits in its system's folder or in one group folder under it" in findings(tree)


def test_more_than_seven_pages_side_by_side_are_refused(tree: Path) -> None:
    for word in ("Alpha", "Bravo", "Delta", "Echo", "Golf", "Hotel", "Kilo"):
        (tree / "ostler" / f"{word.lower()}.md").write_text(page(word, "One more."), encoding="utf-8")
    assert "ostler/: 8 pages side by side, and a reader holds 7: group them in folders named under `## Parts`" in findings(tree)


def test_a_page_no_link_reaches_is_refused(tree: Path) -> None:
    (tree / "ostler" / "film.md").write_text(page("Film", "A video of a play."), encoding="utf-8")
    assert "ostler/film.md: no link from `ostler.md` reaches it" in findings(tree)


def test_a_bold_name_the_system_lacks_is_refused(tree: Path) -> None:
    (tree / "ostler" / "play.md").write_text(page("Play", "One run of a **surface**."), encoding="utf-8")
    assert "**surface** is no name the `ostler` pages define" in findings(tree)


def test_a_name_defined_twice_is_refused(tree: Path) -> None:
    (tree / "ostler" / "play.md").write_text(page("Play", "One run.", "\n## Lexicon\n\n- **Stories**: work.\n"), encoding="utf-8")
    assert "`Stories` is already defined in `index`" in findings(tree)


def test_a_kind_that_links_its_own_page_is_one_name(tree: Path) -> None:
    text = (tree / "ostler.md").read_text(encoding="utf-8")
    (tree / "ostler.md").write_text(text + "\n## Lexicon\n\n- **Play**: a run of the book. See [Play](ostler/play.md).\n", encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


@pytest.mark.parametrize(
    ("text", "finding"),
    [
        (page("play", "One run."), "a concept is one to three words"),
        (page("Play Run Lap Loop", "One run."), "a concept is one to three words"),
        (page("Replay", "One run."), "the concept `Replay` lives in `replay.md`"),
        (page("Play", "One run.", "\n## Lexicon\n\n- Lap: one try.\n"), "a `Lexicon` line is `- **Name**: what it means`"),
        (page("Play", "One run.").replace("## Never knows", "## Hidden"), "`## Never knows` is required and holds text"),
        (page("Play", "One run.", "\n## Relations\n\n- uses [Film](film.md).\n"), "it links `ostler/film.md`, a page the tree lacks"),
    ],
)
def test_a_malformed_page_is_refused(tree: Path, text: str, finding: str) -> None:
    (tree / "ostler" / "play.md").write_text(text, encoding="utf-8")
    assert finding in findings(tree)


def test_a_header_line_outside_the_keys_is_refused(tree: Path) -> None:
    (tree / "ostler.md").write_text("status: live\ncode: a:b\n\n# Ostler\n\nPlays.\n", encoding="utf-8")
    out = findings(tree)
    assert "ostler.md:1: a page starts at its `# ` heading and holds no header, since every page binds the code: `status: live`" in out
    assert "ostler.md:2: a page starts at its `# ` heading" in out


def test_promoted_technical_spec_coexists_with_design_tree(tree: Path) -> None:
    spec_dir = tree / "matching"
    spec_dir.mkdir(parents=True, exist_ok=True)
    (spec_dir / "ranker.md").write_text(
        "---\ndate: 2026-12-31\nstatus: active\nkind: technical\n---\n\n# Ranker\n\nScores items.\n",
        encoding="utf-8",
    )
    assert run("check", str(tree)).returncode == 0


def test_an_acronym_after_the_first_word_is_a_concept(tree: Path) -> None:
    (tree / "ostler.md").write_text(
        page(
            "Ostler", "Plays.",
            "\n## Flow\n\n- runs on a [Play CLI](ostler/play-cli.md).\n\n"
            "## Interfaces\n\n| From, to | Stated on |\n| --- | --- |\n| operator to play | [Play CLI](ostler/play-cli.md) |\n",
        ), encoding="utf-8"
    )
    (tree / "ostler" / "play.md").rename(tree / "ostler" / "play-cli.md")
    (tree / "ostler" / "play-cli.md").write_text(page("Play CLI", "One run."), encoding="utf-8")
    (tree / "ostler" / "index.md").write_text(SYSTEM_INDEX.replace("play.md", "play-cli.md"), encoding="utf-8")
    assert run("check", str(tree)).returncode == 0
    assert "cli" in run("words", str(tree), "ostler/play-cli").stdout.split()


@pytest.mark.parametrize(
    ("statement", "cited"),
    [
        ("Run by `groom status`.", "`groom`"),
        ("One run of a Surface.", None),
        ("One run. Groom shows it.", None),
        ("One run of `ACME-12` in `coder-47effc862641`.", None),
    ],
)
def test_a_citation_no_page_defines_is_refused(tree: Path, statement: str, cited: str | None) -> None:
    (tree / "ostler" / "play.md").write_text(page("Play", statement), encoding="utf-8")
    done = run("check", str(tree))
    if cited is None:
        assert done.returncode == 0, done.stdout
    else:
        assert f"{cited} is cited and no `ostler` page defines it" in done.stdout


def test_an_outside_name_is_citable_and_no_code_word(tree: Path) -> None:
    text = (tree / "ostler.md").read_text(encoding="utf-8")
    (tree / "ostler.md").write_text(text + "\n## Outside\n\n- **QA**: proof a story works.\n", encoding="utf-8")
    (tree / "ostler" / "play.md").write_text(page("Play", "One run, as the QA needs."), encoding="utf-8")
    assert run("check", str(tree)).returncode == 0
    assert "qa" not in run("words", str(tree), "ostler").stdout.split()


@pytest.mark.parametrize(
    ("drop", "where", "finding"),
    [
        ("## Parts", "ostler.md", "ostler.md: a system page needs `## Parts`"),
        ("## How it works", "ostler.md", "ostler.md: a system page needs `## How it works`"),
        ("## Feature", "ostler/play.md", "a concept states its interface under `## Contract`, `## Feature` or both"),
    ],
)
def test_a_page_without_its_interface_is_refused(tree: Path, drop: str, where: str, finding: str) -> None:
    path = tree / where
    path.write_text(path.read_text(encoding="utf-8").replace(drop, "## Notes"), encoding="utf-8")
    assert finding in findings(tree)


def contract(body: str) -> str:
    return page("Play", "One run.", f"\n## Contract\n\n{body}\n## Why\n\nA `replay` is cheap.\n")


def test_a_contract_item_is_citable_and_a_code_word(tree: Path) -> None:
    text = contract("### `replay(element, *, times=1)`\n\nPlays one element again.\n\nFor the operator, the author.\n\n- `element`: the one played.\n- `times`: how often, and `element` is kept.\n")
    (tree / "ostler" / "play.md").write_text(text, encoding="utf-8")
    assert run("check", str(tree)).stdout.strip() == "ok: 3 pages"
    assert "replay" in run("words", str(tree), "ostler").stdout.split()
    dumped = json.loads(run("dump", str(tree)).stdout)["ostler/play"]
    assert dumped["operations"] == {"replay": "replay(element, *, times=1): Plays one element again."}
    assert dumped["arguments"] == {"replay": ["element", "times"]}
    assert dumped["audiences"] == {"replay": "operator, the author"}


def test_a_contract_item_with_no_argument_needs_its_purpose_only(tree: Path) -> None:
    (tree / "ostler" / "play.md").write_text(contract("### `ReplayError`\n\nRaised when no element is recorded.\n\nFor the author.\n"), encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


@pytest.mark.parametrize(
    ("body", "finding"),
    [
        ("- `replay(element)` plays one element again.\n", "ostler/play.md:11: a `Contract` item is its own section, headed ### `operation(arguments)`"),
        ("### Replay\n\nPlays again.\n", "ostler/play.md:11: a `Contract` heading is ### `operation(arguments)`"),
        ("### `replay()`\n\n- `element`: the one played.\n", "ostler/play.md:11: the line under `replay` says what it is for"),
        ("### `replay()`\n", "ostler/play.md:11: the line under `replay` says what it is for"),
        ("### `replay(element, times=1)`\n\nPlays again.\n\n- `element`: the one played.\n", "ostler/play.md:11: `replay` takes `times`, and no line - `times`: says what it is"),
        ("### `replay --to STATE [NAME]`\n\nPlays again.\n\n- `--to STATE`: where.\n", "ostler/play.md:11: `replay` takes `NAME`, and no line - `NAME`: says what it is"),
        ("### `replay --to STATE`\n\nPlays again.\n", "ostler/play.md:11: `replay` takes `--to`, and no line - `--to`: says what it is"),
        ("### `replay()`\n\nPlays again.\n", "ostler/play.md:11: `replay` has no line saying who it is for, such as `For the operator.`"),
        ("### `replay()`\n\nPlays again.\n\n### `replay()`\n\nPlays twice.\n", "ostler/play.md:15: `replay` already has a section on this page"),
    ],
)
def test_a_contract_item_that_is_not_a_whole_section_is_refused(tree: Path, body: str, finding: str) -> None:
    (tree / "ostler" / "play.md").write_text(contract(body), encoding="utf-8")
    assert finding in findings(tree)


def test_a_system_page_without_a_diagram_is_refused(tree: Path) -> None:
    path = tree / "ostler.md"
    path.write_text(path.read_text(encoding="utf-8").replace("```mermaid", "```text"), encoding="utf-8")
    assert "ostler.md: a system page draws its parts in a ```mermaid diagram" in findings(tree)


def test_a_name_inside_a_code_block_is_never_cited(tree: Path) -> None:
    body = "\n## Feature\n\n```json\n{\"Ledger\": \"Advisor\"}\n```\n"
    (tree / "ostler" / "play.md").write_text(page("Play", "One run.", body), encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


def test_a_table_header_cites_nothing(tree: Path) -> None:
    body = "\n## Map\n\n| Use case | What moves | Read |\n| --- | --- | --- |\n"
    (tree / "ostler" / "play.md").write_text(page("Play", "One run.", body), encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


def test_a_page_links_a_use_case_of_a_manual(tree: Path) -> None:
    (tree / "ostler" / "manuals").mkdir()
    (tree / "ostler" / "manuals" / "plays.md").write_text("# plays\n\n## U1. Play once\n", encoding="utf-8")
    body = "\n## Map\n\n- [U1](manuals/plays.md#u1-play-once) plays once.\n"
    (tree / "ostler" / "play.md").write_text(page("Play", "One run.", body), encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


def test_a_part_of_a_manual_is_a_manual_and_its_links_are_checked(tree: Path) -> None:
    (tree / "ostler" / "manuals" / "plays").mkdir(parents=True)
    (tree / "ostler" / "manuals" / "plays" / "once.md").write_text("# plays: once\n\n1. Run it ([rewind](../../play.md#rewind)).\n", encoding="utf-8")
    body = "### `replay()`\n\nPlays [once](manuals/plays/once.md), and always ends.\n\nFor the operator.\n"
    (tree / "ostler" / "play.md").write_text(contract(body), encoding="utf-8")

    found = findings(tree)

    assert "ostler/manuals/plays/once.md:3: `../../play.md#rewind` reaches no `Contract` item of `ostler/play.md`" in found
    assert "is no manual" not in found and "ostler/manuals/plays/once.md: " not in found


def test_a_link_to_a_missing_manual_is_refused(tree: Path) -> None:
    body = "\n## Map\n\n- [U1](manuals/gone.md#u1) plays once.\n"
    (tree / "ostler" / "play.md").write_text(page("Play", "One run.", body), encoding="utf-8")
    assert "`manuals/gone.md#u1` is no manual of the system" in findings(tree)


def with_manual(tree: Path, flow: str) -> None:
    (tree / "ostler" / "manuals").mkdir()
    (tree / "ostler" / "manuals" / "plays.md").write_text(f"# plays\n\n## U1. Play once\n\n1. Run `ostler play`. {flow}\n", encoding="utf-8")
    (tree / "ostler" / "play.md").write_text(contract("### `replay()`\n\nPlays again, and always ends.\n\nFor the operator.\n"), encoding="utf-8")


def test_a_flow_links_a_contract_item_a_concept_states(tree: Path) -> None:
    with_manual(tree, "([replay](../play.md#replay))")
    done = run("check", str(tree))
    assert (done.returncode, done.stdout.strip()) == (0, "ok: 3 pages")


def test_a_flow_link_to_no_contract_item_is_refused(tree: Path) -> None:
    with_manual(tree, "([rewind](../play.md#rewind))")
    assert "ostler/manuals/plays.md:5: `../play.md#rewind` reaches no `Contract` item of `ostler/play.md`" in findings(tree)


@pytest.mark.parametrize(
    ("section", "finding"),
    [
        ("## Rules\n\n- A play ends.", "ostler/play.md: no page holds `## Rules`: a rule is part of a `Contract` item"),
        ("## Words\n\n- **Lap**: one try.", "ostler/play.md: no page holds `## Words`: it is `## Lexicon`"),
        ("## Holds\n\nIts records.", "ostler/play.md: no page holds `## Holds`: it is `## Feature`"),
        ("## Kinds\n\n- **Lap**: one try.", "ostler/play.md: no page holds `## Kinds`: a kind is a `## Lexicon` line"),
        ("## Relations\n\n- walks a book.", "ostler/play.md: no page holds `## Relations`: the system page's `Interfaces` table states each one"),
        ("## Fails\n\nIt stops.", "ostler/play.md: no page holds `## Fails`: it is `## Failure modes`"),
    ],
)
def test_a_retired_section_is_refused(tree: Path, section: str, finding: str) -> None:
    (tree / "ostler" / "play.md").write_text(page("Play", "One run.", f"\n{section}\n"), encoding="utf-8")
    assert finding in findings(tree)


def test_an_environment_variable_is_no_citation(tree: Path) -> None:
    body = "\n## Limits\n\nThe shell sets `PLAY_MAX_S` before a play.\n"
    (tree / "ostler" / "play.md").write_text(page("Play", "One run.", body), encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


def test_a_field_a_code_block_shows_is_citable(tree: Path) -> None:
    play = tree / "ostler" / "play.md"
    play.write_text(play.read_text(encoding="utf-8") + "\n## Failure modes\n\nA play parked on a gate keeps `waiting_on`.\n", encoding="utf-8")
    assert "`waiting_on` is cited" in findings(tree)
    play.write_text(play.read_text(encoding="utf-8") + "\n```text\nwaiting_on   the gate\n```\n", encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


def test_a_diagram_defines_no_field(tree: Path) -> None:
    play = tree / "ostler" / "play.md"
    play.write_text(
        play.read_text(encoding="utf-8") + "\n## Fails\n\nIt keeps `waiting_on`.\n\n```mermaid\nflowchart LR\n    waiting_on --> done\n```\n",
        encoding="utf-8",
    )
    assert "`waiting_on` is cited" in findings(tree)


def test_a_system_page_without_its_interfaces_is_refused(tree: Path) -> None:
    system = tree / "ostler.md"
    system.write_text(system.read_text(encoding="utf-8").replace("## Interfaces", "## Boundaries"), encoding="utf-8")
    assert "ostler.md: a system page needs `## Interfaces`" in findings(tree)


def test_an_interface_row_that_links_no_page_is_refused(tree: Path) -> None:
    system = tree / "ostler.md"
    system.write_text(
        system.read_text(encoding="utf-8").replace("| operator to play |", "| operator to nothing | one word | nowhere |\n| operator to play |"),
        encoding="utf-8",
    )
    assert "an `Interfaces` row links the page that states what crosses" in findings(tree)


def test_a_concept_no_interface_row_names_is_refused(tree: Path) -> None:
    system = tree / "ostler.md"
    system.write_text(
        system.read_text(encoding="utf-8").replace("| one element | [Play](ostler/play.md) |", "| one element | [Ostler](ostler.md) |"),
        encoding="utf-8",
    )
    assert "ostler/play.md: no row of `ostler.md`'s `Interfaces` names it" in findings(tree)


def test_a_link_to_a_heading_of_the_same_page_is_no_page(tree: Path) -> None:
    system = tree / "ostler.md"
    system.write_text(system.read_text(encoding="utf-8") + "\n## Why\n\nSee [the table](#interfaces).\n", encoding="utf-8")
    assert run("check", str(tree)).returncode == 0


def built_on(tree: Path, flow: str) -> None:
    (tree / "groom.md").write_text(
        page("Groom", "Shows what ostler does.", f"\n## Flow\n\n{flow}\n\n## Outside\n\n- **Ostler**: the tool that plays a book. See [Ostler](ostler.md).\n"),
        encoding="utf-8",
    )


def test_a_concept_borrowed_from_a_system_it_builds_on_is_linked(tree: Path) -> None:
    built_on(tree, "It shows each [play](ostler/play.md) as it ends, and every later play too.")
    assert run("check", str(tree)).stdout.startswith("ok")


def test_a_concept_borrowed_with_no_link_is_refused(tree: Path) -> None:
    built_on(tree, "It shows both plays as they end.")
    assert "groom.md:11: `Play` is a concept of `ostler`, and the page links `ostler/play.md` nowhere" in findings(tree)


def test_a_system_that_names_no_other_system_outside_owes_it_no_link(tree: Path) -> None:
    (tree / "groom.md").write_text(page("Groom", "Shows a run.", "\n## Flow\n\nIt shows each play as it ends.\n"), encoding="utf-8")
    assert run("check", str(tree)).stdout.startswith("ok")


def test_a_shape_claim_cites_a_skill_and_names_a_family_no_page_defines(tree: Path) -> None:
    system = tree / "ostler.md"
    claim = '\n## Shape\n\n- **Structure**: one module per page, per `code-structure` "One page, one module".\n  - Language: Python\n'
    system.write_text(system.read_text(encoding="utf-8") + claim, encoding="utf-8")

    assert run("check", str(tree)).returncode == 0


def test_a_system_page_can_link_to_sibling_product_pages_and_manuals(tmp_path: Path) -> None:
    root = tmp_path / "services" / "acme" / "systems"
    (root / "acme").mkdir(parents=True)
    product_feature = tmp_path / "products" / "acme" / "features" / "scoring.md"
    product_manual = tmp_path / "products" / "acme" / "manuals" / "journey.md"
    product_mockup = tmp_path / "products" / "acme" / "mockups" / "screen.html"
    product_feature.parent.mkdir(parents=True)
    product_manual.parent.mkdir(parents=True)
    product_mockup.parent.mkdir(parents=True)
    product_feature.write_text("# Scoring Know-How\n\nHow scoring works.\n", encoding="utf-8")
    product_manual.write_text("# Journey\n\n## U1. Start\n\nSteps.\n", encoding="utf-8")
    product_mockup.write_text("<html><body>Mockup</body></html>\n", encoding="utf-8")
    (root / "acme.md").write_text(
        page(
            "Acme",
            "Runs acme.",
            "\n## Flow\n\nSee [Scoring](../../../products/acme/features/scoring.md), "
            "[Screen](../../../products/acme/mockups/screen.html), and "
            "[U1](../../../products/acme/manuals/journey.md#u1-start) via [Play](acme/play.md).\n\n"
            "## Interfaces\n\n| From, to | What crosses | Stated on |\n| --- | --- | --- |\n"
            "| operator to play | one element | [Play](acme/play.md) |\n",
        ),
        encoding="utf-8",
    )
    (root / "acme" / "play.md").write_text(page("Play", "One run of an element."), encoding="utf-8")
    (root / "acme" / "index.md").write_text(
        "# Acme\n\nWhat runs acme.\n\n- [Play](play.md): one run. Read it when a play failed.\n",
        encoding="utf-8",
    )
    assert run("check", str(root)).returncode == 0


def test_a_broken_product_page_link_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "services" / "acme" / "systems"
    (root / "acme").mkdir(parents=True)
    (tmp_path / "products" / "acme").mkdir(parents=True)
    (root / "acme.md").write_text(
        page(
            "Acme",
            "Runs acme.",
            "\n## Flow\n\nSee [Missing](../../../products/acme/features/missing.md) via [Play](acme/play.md).\n\n"
            "## Interfaces\n\n| From, to | What crosses | Stated on |\n| --- | --- | --- |\n"
            "| operator to play | one element | [Play](acme/play.md) |\n",
        ),
        encoding="utf-8",
    )
    (root / "acme" / "play.md").write_text(page("Play", "One run of an element."), encoding="utf-8")
    (root / "acme" / "index.md").write_text(
        "# Acme\n\nWhat runs acme.\n\n- [Play](play.md): one run. Read it when a play failed.\n",
        encoding="utf-8",
    )
    assert "is no product page on disk" in findings(root)
