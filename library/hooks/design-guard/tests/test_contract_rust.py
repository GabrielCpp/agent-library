"""What the rust reader hands the contract checks, read straight from small source files."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from code_model import Code

HOOK = Path(__file__).resolve().parents[1]


@pytest.fixture
def contract(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(HOOK))
    return importlib.import_module("contract_code")


def write(top: Path, rel: str, source: str) -> str:
    target = top / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return rel


def parameters(code: Code, name: str) -> list[frozenset[str]]:
    return [found for _, found in code.callables[name]]


def test_a_free_function_is_read_by_its_parameters(contract: ModuleType, tmp_path: Path) -> None:
    rel = write(tmp_path, "src/lib.rs", "pub fn run(depth: u8, name: &str) -> bool { true }\n")
    code = contract.read_code(tmp_path, [rel])
    assert parameters(code, "run") == [frozenset({"depth", "name"})]
    assert code.callables["run"][0][0] == "src/lib.rs:1"


def test_a_receiver_is_never_a_parameter(contract: ModuleType, tmp_path: Path) -> None:
    source = (
        "struct S;\nimpl S {\n    fn a(self, x: u8) {}\n    fn b(&self, x: u8) {}\n"
        "    fn c(&mut self, x: u8) {}\n    fn d(mut self, x: u8) {}\n    fn e(self: Box<Self>, x: u8) {}\n}\n"
    )
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert [parameters(code, n) for n in "abcde"] == [[frozenset({"x"})]] * 5


def test_a_mut_binding_is_named_by_its_variable(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "fn f(mut x: u8, y: u8) {}\n")])
    assert parameters(code, "f") == [frozenset({"x", "y"})]


def test_a_pattern_parameter_is_skipped(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "fn f((a, b): (u8, u8), c: u8) {}\n")])
    assert parameters(code, "f") == [frozenset({"c"})]


def test_a_trait_signature_without_a_body_is_a_callable(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "pub trait T { fn step(&self, depth: u8); }\n")])
    assert parameters(code, "step") == [frozenset({"depth"})]


def test_a_struct_without_a_constructor_is_read_by_its_public_fields(contract: ModuleType, tmp_path: Path) -> None:
    source = "pub struct Step { pub depth: u8, pub(crate) kind: u8, hidden: u8 }\n"
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert parameters(code, "Step") == [frozenset({"depth", "kind"})]


def test_a_struct_with_new_is_read_by_the_parameters_of_new(contract: ModuleType, tmp_path: Path) -> None:
    source = "pub struct Step { pub depth: u8 }\nimpl Step { pub fn new(name: &str, mut size: u8) -> Self { Step { depth: 1 } } }\n"
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert parameters(code, "Step") == [frozenset({"name", "size"})]


def test_a_new_in_a_trait_impl_is_not_a_constructor(contract: ModuleType, tmp_path: Path) -> None:
    source = "pub struct Step { pub depth: u8 }\nimpl Make for Step { fn new(other: u8) -> Self { Step { depth: 1 } } }\n"
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert parameters(code, "Step") == [frozenset({"depth"})]


def test_a_constructor_in_another_file_counts(contract: ModuleType, tmp_path: Path) -> None:
    files = [
        write(tmp_path, "a.rs", "pub struct Step { pub depth: u8 }\n"),
        write(tmp_path, "b.rs", "impl Step { pub fn new(name: u8) -> Self { Step { depth: name } } }\n"),
    ]
    assert parameters(contract.read_code(tmp_path, files), "Step") == [frozenset({"name"})]


def test_an_enum_and_a_trait_are_callables_without_parameters(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "pub enum Mode { A, B }\npub trait Hold {}\n")])
    assert parameters(code, "Mode") == [frozenset()]
    assert parameters(code, "Hold") == [frozenset()]


def test_a_finding_matches_a_rust_function_by_its_parameters(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "pub fn run(depth: u8) {}\n")])
    assert contract.item_findings("page", "run", "(depth)", ["depth"], code) == []
    assert "does not take" in contract.item_findings("page", "run", "(depth, extra)", ["depth", "extra"], code)[0]


def test_names_hold_every_identifier(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "struct Hold { field: Kind }\nfn go() { let value = other(); }\n")])
    assert {"Hold", "field", "Kind", "go", "value", "other"} <= code.names


def test_literals_hold_string_content_without_quotes(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", 'fn go() { run("rewind"); raw(r#"--to"#); }\n')])
    assert {"rewind", "--to"} <= code.literals


def test_a_test_module_is_never_read(contract: ModuleType, tmp_path: Path) -> None:
    source = 'fn kept() {}\n#[cfg(test)]\nmod tests { fn hidden(x: u8) { env::var("SKIPPED"); } }\n'
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert "kept" in code.callables
    assert "hidden" not in code.callables
    assert "SKIPPED" not in code.environment


def test_a_test_function_is_never_read(contract: ModuleType, tmp_path: Path) -> None:
    source = "#[test]\nfn plain() {}\n#[tokio::test]\nasync fn waits() {}\nfn kept() {}\n"
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert set(code.callables) == {"kept"}


def test_methods_hold_public_inherent_functions_and_every_trait_impl_function(contract: ModuleType, tmp_path: Path) -> None:
    source = (
        "pub struct Run;\nimpl Run { pub fn start(&self) {} fn private(&self) {} }\n"
        "impl Hold for Run { fn release(&self) {} }\n"
    )
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert code.methods["a.rs:1"] == frozenset({"start", "release"})


def test_a_constructor_is_not_a_method(contract: ModuleType, tmp_path: Path) -> None:
    source = "pub struct Run;\nimpl Run { pub fn new() -> Self { Run } pub fn start(&self) {} }\n"
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert code.methods["a.rs:1"] == frozenset({"start"})


def test_methods_come_from_an_impl_in_another_file(contract: ModuleType, tmp_path: Path) -> None:
    files = [
        write(tmp_path, "a.rs", "pub struct Run;\n"),
        write(tmp_path, "b.rs", "impl Run { pub fn start(&self) {} }\n"),
    ]
    assert contract.read_code(tmp_path, files).methods["a.rs:1"] == frozenset({"start"})


def test_a_trait_lists_the_functions_of_its_body_as_methods(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "trait Hold { fn release(&self); fn grab(&self) {} }\n")])
    assert code.methods["a.rs:1"] == frozenset({"release", "grab"})


def test_state_findings_name_a_state_the_methods_lack(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "pub struct Run;\nimpl Run { pub fn start(&self) {} }\n")])
    findings = contract.state_findings("page", ["start", "stop"], {"Run": []}, set(), code)
    assert len(findings) == 1
    assert "no public method `stop`" in findings[0]


def test_state_findings_refuse_a_public_method_no_page_lists(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "pub struct Run;\nimpl Run { pub fn start(&self) {} pub fn extra(&self) {} }\n")])
    findings = contract.state_findings("page", ["start"], {"Run": []}, set(), code)
    assert len(findings) == 1
    assert "`extra`" in findings[0]


def test_a_long_attribute_with_a_name_is_a_flag(contract: ModuleType, tmp_path: Path) -> None:
    source = 'struct Cli {\n    #[arg(long = "out")]\n    output: String,\n}\n'
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    assert code.flags == {"--out": "a.rs:3"}


def test_a_bare_long_attribute_takes_the_field_name(contract: ModuleType, tmp_path: Path) -> None:
    source = "struct Cli {\n    #[clap(long)]\n    dry_run: bool,\n}\n"
    assert contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)]).flags == {"--dry-run": "a.rs:3"}


def test_a_field_without_long_is_no_flag(contract: ModuleType, tmp_path: Path) -> None:
    source = "struct Cli {\n    #[arg(short)]\n    quiet: bool,\n    plain: bool,\n}\n"
    assert contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)]).flags == {}


def test_a_long_attribute_on_an_enum_variant_is_a_flag(contract: ModuleType, tmp_path: Path) -> None:
    source = 'enum Cmd {\n    #[arg(long = "all")]\n    Run,\n}\n'
    assert contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)]).flags == {"--all": "a.rs:3"}


def test_a_long_method_call_is_a_flag(contract: ModuleType, tmp_path: Path) -> None:
    source = 'fn build() {\n    Arg::new("x").long("verbose");\n}\n'
    assert contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)]).flags == {"--verbose": "a.rs:2"}


def test_the_first_read_of_a_flag_keeps_its_place(contract: ModuleType, tmp_path: Path) -> None:
    source = 'fn a() { x.long("same"); }\nfn b() { x.long("same"); }\n'
    assert contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)]).flags == {"--same": "a.rs:1"}


@pytest.mark.parametrize(
    "call",
    ['env::var("X")', 'std::env::var("X")', 'env::var_os("X")', 'env!("X")', 'option_env!("X")', 'std::env!("X")'],
)
def test_an_environment_read_names_its_variable(contract: ModuleType, tmp_path: Path, call: str) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", f"fn go() {{\n    {call};\n}}\n")])
    assert code.environment == {"X": "a.rs:2"}


def test_an_arg_env_setting_is_an_environment_variable(contract: ModuleType, tmp_path: Path) -> None:
    source = 'struct Cli {\n    #[arg(long, env = "CLI_TOKEN")]\n    token: String,\n}\n'
    assert contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)]).environment == {"CLI_TOKEN": "a.rs:2"}


def test_an_env_assignment_outside_an_arg_attribute_is_no_read(contract: ModuleType, tmp_path: Path) -> None:
    source = 'struct Cli {\n    #[serde(env = "NOT_READ")]\n    token: String,\n}\nfn go() { other::var("ALSO_NOT"); }\n'
    assert contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)]).environment == {}


def test_surface_findings_refuse_a_flag_and_a_variable_no_page_states(contract: ModuleType, tmp_path: Path) -> None:
    source = 'struct Cli {\n    #[arg(long, env = "CLI_TOKEN")]\n    dry_run: bool,\n}\n'
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", source)])
    findings = contract.surface_findings("sys", "the page", code)
    assert len(findings) == 2
    assert contract.surface_findings("sys", "--dry-run and CLI_TOKEN", code) == []


def test_owners_hold_a_public_function_with_its_parameter_lines(contract: ModuleType, tmp_path: Path) -> None:
    source = "pub fn run(\n    depth: u8,\n    mut name: u8,\n    _skip: u8,\n) {}\nfn hidden(x: u8) {}\n"
    owned = contract.owners(tmp_path, [write(tmp_path, "src/a.rs", source)])
    assert set(owned) == {"run"}
    assert (owned["run"].kind, owned["run"].where, owned["run"].parameters) == ("function", "src/a.rs", {"depth": 2, "name": 3})


def test_owners_hold_a_public_type_with_its_fields_and_constructor(contract: ModuleType, tmp_path: Path) -> None:
    source = (
        "pub struct Step {\n    pub depth: u8,\n    pub _tag: u8,\n    hidden: u8,\n}\n"
        "impl Step {\n    pub fn new(\n        size: u8,\n    ) -> Self { Step { depth: 1, _tag: 1, hidden: 1 } }\n}\n"
    )
    owned = contract.owners(tmp_path, [write(tmp_path, "a.rs", source)])
    assert (owned["Step"].kind, owned["Step"].parameters) == ("class", {"depth": 2, "size": 8})
    assert "Step.new" not in owned


def test_owners_leave_out_a_private_type_and_its_methods(contract: ModuleType, tmp_path: Path) -> None:
    source = "struct Hidden { pub x: u8 }\nimpl Hidden { pub fn go(&self) {} }\n"
    assert contract.owners(tmp_path, [write(tmp_path, "a.rs", source)]) == {}


def test_owners_hold_public_methods_and_every_trait_impl_method(contract: ModuleType, tmp_path: Path) -> None:
    source = (
        "pub struct Run;\nimpl Run { pub fn start(&self, depth: u8) {} fn private(&self) {} }\n"
        "impl Hold for Run { fn release(&self, now: bool) {} }\n"
    )
    owned = contract.owners(tmp_path, [write(tmp_path, "a.rs", source)])
    assert set(owned) == {"Run", "Run.start", "Run.release"}
    assert owned["Run.start"].kind == "method"
    assert owned["Run.start"].parameters == {"depth": 2}
    assert owned["Run.release"].parameters == {"now": 3}


def test_owners_hold_the_methods_of_a_public_trait(contract: ModuleType, tmp_path: Path) -> None:
    owned = contract.owners(tmp_path, [write(tmp_path, "a.rs", "pub trait Hold {\n    fn release(&self, now: bool);\n}\n")])
    assert owned["Hold"].kind == "class"
    assert owned["Hold.release"].parameters == {"now": 2}


def test_owners_skip_test_code(contract: ModuleType, tmp_path: Path) -> None:
    source = "#[cfg(test)]\nmod tests { pub fn helper() {} }\n#[test]\npub fn check() {}\npub fn kept() {}\n"
    assert set(contract.owners(tmp_path, [write(tmp_path, "a.rs", source)])) == {"kept"}


def test_a_subcommand_enum_gives_a_command_per_variant(contract: ModuleType, tmp_path: Path) -> None:
    source = "#[derive(Debug, Subcommand)]\nenum Cmd { RunAll { x: u8 }, Stop(u8), Plain }\nenum Other { Nope }\n"
    rel = write(tmp_path, "src/main.rs", source)
    assert contract.command_names(tmp_path, [rel], [rel]) == {"run-all", "stop", "plain"}


def test_a_bin_table_and_the_package_with_a_main_give_commands(contract: ModuleType, tmp_path: Path) -> None:
    manifest = write(tmp_path, "tool/Cargo.toml", '[package]\nname = "tool"\n\n[[bin]]\nname = "tool-extra"\npath = "src/extra.rs"\n')
    main = write(tmp_path, "tool/src/main.rs", "fn main() {}\n")
    assert contract.command_names(tmp_path, [manifest, main], [main]) == {"tool", "tool-extra"}


def test_a_package_without_a_main_gives_only_its_bins(contract: ModuleType, tmp_path: Path) -> None:
    manifest = write(tmp_path, "tool/Cargo.toml", '[package]\nname = "tool"\n\n[[bin]]\nname = "tool-extra"\n')
    lib = write(tmp_path, "tool/src/lib.rs", "pub fn f() {}\n")
    assert contract.command_names(tmp_path, [manifest, lib], [lib]) == {"tool-extra"}


def test_a_manifest_beside_no_read_file_gives_nothing(contract: ModuleType, tmp_path: Path) -> None:
    manifest = write(tmp_path, "other/Cargo.toml", '[package]\nname = "other"\n')
    lib = write(tmp_path, "tool/src/main.rs", "fn main() {}\n")
    assert contract.command_names(tmp_path, [manifest, lib], [lib]) == set()


def test_a_manifest_that_does_not_parse_is_skipped(contract: ModuleType, tmp_path: Path) -> None:
    manifest = write(tmp_path, "Cargo.toml", "[package\nname =")
    main = write(tmp_path, "src/main.rs", "fn main() {}\n")
    assert contract.command_names(tmp_path, [manifest, main], [main]) == set()


def test_a_root_manifest_names_the_package_for_src_main(contract: ModuleType, tmp_path: Path) -> None:
    manifest = write(tmp_path, "Cargo.toml", '[package]\nname = "root-tool"\n')
    main = write(tmp_path, "src/main.rs", "fn main() {}\n")
    assert contract.command_names(tmp_path, [manifest, main], [main]) == {"root-tool"}


def test_source_that_does_not_parse_still_reads(contract: ModuleType, tmp_path: Path) -> None:
    code = contract.read_code(tmp_path, [write(tmp_path, "a.rs", "pub fn good(x: u8) {}\nfn broken( {{{\n")])
    assert parameters(code, "good") == [frozenset({"x"})]
