"""What the typescript reader gives the contract findings: definitions, surface, owners and commands."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import ModuleType

import pytest

HOOK = str(Path(__file__).resolve().parents[1])


@pytest.fixture
def cc(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(HOOK)
    return importlib.import_module("contract_code")


def write(top: Path, sources: dict[str, str]) -> list[str]:
    for rel, source in sources.items():
        (top / rel).parent.mkdir(parents=True, exist_ok=True)
        (top / rel).write_text(source, encoding="utf-8")
    return [rel for rel in sources if rel.endswith((".ts", ".tsx", ".mts"))]


def read(cc: ModuleType, top: Path, source: str, rel: str = "a.ts"):
    return cc.read_code(top, write(top, {rel: source}))


def parameters(code, name: str) -> list[frozenset[str]]:
    return [found for _, found in code.callables[name]]


def test_function_declaration_gives_its_parameters(cc, tmp_path):
    code = read(cc, tmp_path, "export function run(a: number, b: string) {}")
    assert parameters(code, "run") == [frozenset({"a", "b"})]


def test_arrow_function_const_gives_its_parameters(cc, tmp_path):
    code = read(cc, tmp_path, "const run = (a: number, b = 2) => a;")
    assert parameters(code, "run") == [frozenset({"a", "b"})]


def test_function_expression_let_gives_its_parameters(cc, tmp_path):
    code = read(cc, tmp_path, "let run = function (a: number) { return a; };")
    assert parameters(code, "run") == [frozenset({"a"})]


def test_bare_arrow_parameter_is_read(cc, tmp_path):
    code = read(cc, tmp_path, "const run = x => x;")
    assert parameters(code, "run") == [frozenset({"x"})]


def test_optional_parameter_is_its_name(cc, tmp_path):
    code = read(cc, tmp_path, "function run(kind?: string) {}")
    assert parameters(code, "run") == [frozenset({"kind"})]


def test_rest_parameter_is_its_name(cc, tmp_path):
    code = read(cc, tmp_path, "function run(...rest: number[]) {}")
    assert parameters(code, "run") == [frozenset({"rest"})]


def test_this_parameter_is_the_receiver(cc, tmp_path):
    code = read(cc, tmp_path, "function run(this: Foo, x: number) {}")
    assert parameters(code, "run") == [frozenset({"x"})]


def test_destructured_parameter_gives_each_bound_name(cc, tmp_path):
    code = read(cc, tmp_path, "function run({ a, b: c, d = 1, ...others }: Options) {}")
    assert parameters(code, "run") == [frozenset({"a", "c", "d", "others"})]


def test_method_gives_its_parameters_without_the_receiver(cc, tmp_path):
    code = read(cc, tmp_path, "class A { go(x: number) {} }")
    assert parameters(code, "go") == [frozenset({"x"})]


def test_abstract_method_signature_gives_its_parameters(cc, tmp_path):
    code = read(cc, tmp_path, "abstract class A { abstract go(z: number): void; }")
    assert parameters(code, "go") == [frozenset({"z"})]


def test_interface_method_signature_gives_its_parameters(cc, tmp_path):
    code = read(cc, tmp_path, "interface I { go(x: string): void; }")
    assert parameters(code, "go") == [frozenset({"x"})]


def test_callable_place_is_file_and_line(cc, tmp_path):
    code = read(cc, tmp_path, "\n\nfunction run() {}")
    assert code.callables["run"][0][0] == "a.ts:3"


def test_tsx_file_is_read(cc, tmp_path):
    code = read(cc, tmp_path, "export const View = (props: P) => <div>{props.x}</div>;", rel="v.tsx")
    assert parameters(code, "View") == [frozenset({"props"})]


def test_class_with_constructor_takes_its_parameters(cc, tmp_path):
    code = read(cc, tmp_path, "class A { n = 1; constructor(a: number, b: string) {} }")
    assert parameters(code, "A") == [frozenset({"a", "b"})]


def test_constructor_parameter_property_is_a_parameter(cc, tmp_path):
    code = read(cc, tmp_path, "class A { constructor(public readonly p: number, private q: string, r: number) {} }")
    assert parameters(code, "A") == [frozenset({"p", "q", "r"})]


def test_class_without_constructor_takes_public_properties(cc, tmp_path):
    code = read(cc, tmp_path, "class A { a: number; b = 2; private c = 3; protected d = 4; #e = 5; _f = 6; static g = 7; }")
    assert parameters(code, "A") == [frozenset({"a", "b"})]


def test_class_without_constructor_takes_parent_constructor(cc, tmp_path):
    code = read(cc, tmp_path, "class B { constructor(x: number) {} } class A extends B { y = 1; }")
    assert parameters(code, "A") == [frozenset({"x", "y"})]


def test_interface_is_a_callable_with_its_property_names(cc, tmp_path):
    code = read(cc, tmp_path, "interface I { a: number; b?: string; go(): void; }")
    assert parameters(code, "I") == [frozenset({"a", "b"})]


def test_object_type_alias_is_a_callable_with_its_property_names(cc, tmp_path):
    code = read(cc, tmp_path, "type T = { a: number; b?: string };")
    assert parameters(code, "T") == [frozenset({"a", "b"})]


def test_union_type_alias_is_not_a_callable(cc, tmp_path):
    code = read(cc, tmp_path, "type T = 'a' | 'b';")
    assert "T" not in code.callables


def test_enum_is_a_callable_with_no_parameters(cc, tmp_path):
    code = read(cc, tmp_path, "enum E { A, B }")
    assert parameters(code, "E") == [frozenset()]


def test_item_finding_passes_for_matching_function(cc, tmp_path):
    code = read(cc, tmp_path, "export function run(a: number, b: string) {}")
    assert cc.item_findings("page", "run", "(a, b)", ["a", "b"], code) == []


def test_item_finding_names_a_parameter_the_function_lacks(cc, tmp_path):
    code = read(cc, tmp_path, "export function run(a: number) {}")
    found = cc.item_findings("page", "run", "(a, b)", ["a", "b"], code)
    assert len(found) == 1 and "`b`" in found[0]


def test_names_hold_every_identifier(cc, tmp_path):
    code = read(cc, tmp_path, "const alpha = beta.gamma; interface Delta { eps: number }")
    assert {"alpha", "beta", "gamma", "Delta", "eps"} <= code.names


def test_literals_hold_string_contents_without_quotes(cc, tmp_path):
    code = read(cc, tmp_path, "const a = 'one'; const b = \"two\"; const c = `three`;")
    assert {"one", "two", "three"} <= code.literals


def test_template_with_substitution_is_not_a_literal(cc, tmp_path):
    code = read(cc, tmp_path, "const c = `x${y}z`;")
    assert "x${y}z" not in code.literals


def test_methods_hold_public_methods_of_the_class(cc, tmp_path):
    code = read(cc, tmp_path, "class A { go() {} private hide() {} protected guard() {} #secret() {} constructor() {} }")
    assert code.methods["a.ts:1"] == frozenset({"go"})


def test_methods_include_abstract_signatures(cc, tmp_path):
    code = read(cc, tmp_path, "abstract class A { abstract go(): void; }")
    assert code.methods["a.ts:1"] == frozenset({"go"})


def test_methods_include_those_of_a_defined_parent(cc, tmp_path):
    code = read(cc, tmp_path, "class B { base() {} }\nclass A extends B { own() {} }")
    assert code.methods["a.ts:2"] == frozenset({"base", "own"})


def test_methods_take_a_parent_from_another_file(cc, tmp_path):
    files = write(tmp_path, {"b.ts": "export class B { base() {} }", "a.ts": "class A extends B { own() {} }"})
    code = cc.read_code(tmp_path, files)
    assert code.methods["a.ts:1"] == frozenset({"base", "own"})


def test_unknown_parent_adds_no_methods(cc, tmp_path):
    code = read(cc, tmp_path, "class A extends Outside { own() {} }")
    assert code.methods["a.ts:1"] == frozenset({"own"})


def test_cyclic_parents_terminate(cc, tmp_path):
    code = read(cc, tmp_path, "class A extends B { a() {} }\nclass B extends A { b() {} }")
    assert code.methods["a.ts:1"] == frozenset({"a", "b"})


def test_state_findings_use_class_methods(cc, tmp_path):
    code = read(cc, tmp_path, "class Flow { constructor(a: number) {} start() {} extra() {} }")
    found = cc.state_findings("page", ["start", "stop"], {"Flow": ["a"]}, set(), code)
    assert any("`stop`" in f for f in found) and any("`extra`" in f for f in found)


def test_inherited_stays_empty(cc, tmp_path):
    code = read(cc, tmp_path, "class B { x = 1 } class A extends B {}")
    assert code.inherited == {}


def test_option_call_gives_long_flag(cc, tmp_path):
    code = read(cc, tmp_path, "program.option('-p, --port <n>', 'port');")
    assert code.flags == {"--port": "a.ts:1"}


def test_required_option_call_gives_flag(cc, tmp_path):
    code = read(cc, tmp_path, "program.requiredOption('--name <s>');")
    assert set(code.flags) == {"--name"}


def test_new_option_gives_flag(cc, tmp_path):
    code = read(cc, tmp_path, "program.addOption(new Option('--mode <m>'));")
    assert set(code.flags) == {"--mode"}


def test_option_without_dash_gives_flag(cc, tmp_path):
    code = read(cc, tmp_path, "yargs.option('port', { type: 'number' });")
    assert set(code.flags) == {"--port"}


def test_short_only_option_gives_no_flag(cc, tmp_path):
    code = read(cc, tmp_path, "program.option('-p <n>');")
    assert code.flags == {}


def test_parse_args_options_give_a_flag_per_key(cc, tmp_path):
    code = read(cc, tmp_path, "parseArgs({ options: { foo: { type: 'string' }, 'bar-baz': { type: 'boolean' }, ...more } });")
    assert set(code.flags) == {"--foo", "--bar-baz"}


def test_flag_keeps_the_first_place(cc, tmp_path):
    code = read(cc, tmp_path, "program.option('--port <n>');\nprogram.option('--port <n>');")
    assert code.flags["--port"] == "a.ts:1"


def test_unstated_flag_is_a_surface_finding(cc, tmp_path):
    code = read(cc, tmp_path, "program.option('--port <n>');")
    assert len(cc.surface_findings("sys", "no flags here", code)) == 1
    assert cc.surface_findings("sys", "the --port flag", code) == []


def test_process_env_member_is_an_environment_variable(cc, tmp_path):
    code = read(cc, tmp_path, "const x = process.env.HOME_DIR;")
    assert code.environment == {"HOME_DIR": "a.ts:1"}


def test_process_env_subscript_is_an_environment_variable(cc, tmp_path):
    code = read(cc, tmp_path, "const x = process.env['TOKEN'];")
    assert set(code.environment) == {"TOKEN"}


def test_import_meta_env_is_an_environment_variable(cc, tmp_path):
    code = read(cc, tmp_path, "const x = import.meta.env.VITE_URL;")
    assert set(code.environment) == {"VITE_URL"}


def test_bun_env_is_an_environment_variable(cc, tmp_path):
    code = read(cc, tmp_path, "const x = Bun.env.BUN_KEY;")
    assert set(code.environment) == {"BUN_KEY"}


def test_deno_env_get_is_an_environment_variable_and_get_is_not(cc, tmp_path):
    code = read(cc, tmp_path, "const x = Deno.env.get('DENO_KEY');")
    assert set(code.environment) == {"DENO_KEY"}


def test_unrelated_env_member_is_not_an_environment_variable(cc, tmp_path):
    code = read(cc, tmp_path, "const x = config.env.NAME;")
    assert code.environment == {}


def test_unstated_environment_variable_is_a_surface_finding(cc, tmp_path):
    code = read(cc, tmp_path, "const x = process.env.SECRET_KEY;")
    assert len(cc.surface_findings("sys", "nothing", code)) == 1


def test_unparsable_file_does_not_raise(cc, tmp_path):
    code = read(cc, tmp_path, "function ok(a) {} class {{{ ((( ")
    assert "ok" in code.callables


def test_unreadable_file_is_skipped(cc, tmp_path):
    (tmp_path / "bad.ts").write_bytes(b"\xff\xfe\x00")
    code = cc.read_code(tmp_path, ["bad.ts", *write(tmp_path, {"a.ts": "function ok() {}"})])
    assert "ok" in code.callables


def owned(cc, tmp_path, source: str):
    return cc.owners(tmp_path, write(tmp_path, {"a.ts": source}))


def test_owner_exported_function(cc, tmp_path):
    found = owned(cc, tmp_path, "export function run(a: number, b: string) {}")
    assert found["run"].kind == "function" and found["run"].where == "a.ts"
    assert found["run"].parameters == {"a": 1, "b": 1}


def test_owner_parameter_has_its_line(cc, tmp_path):
    found = owned(cc, tmp_path, "export function run(\n  a: number,\n  b: string,\n) {}")
    assert found["run"].parameters == {"a": 2, "b": 3}


def test_owner_exported_arrow_const_is_a_function(cc, tmp_path):
    found = owned(cc, tmp_path, "export const run = (a: number) => a;")
    assert found["run"].kind == "function" and set(found["run"].parameters) == {"a"}


def test_owner_skips_unexported_function_class_and_type(cc, tmp_path):
    found = owned(cc, tmp_path, "function f() {}\nclass C {}\ninterface I { a: number }\ntype T = { a: number };\nconst g = () => 1;")
    assert found == {}


def test_owner_skips_underscore_function(cc, tmp_path):
    assert owned(cc, tmp_path, "export function _hidden() {}") == {}


def test_owner_skips_underscore_parameter(cc, tmp_path):
    found = owned(cc, tmp_path, "export function run(_a: number, b: number) {}")
    assert set(found["run"].parameters) == {"b"}


def test_owner_class_has_fields_and_constructor_parameters(cc, tmp_path):
    found = owned(cc, tmp_path, "export class A {\n  x = 1;\n  private y = 2;\n  constructor(a: number, private b: string) {}\n}")
    assert found["A"].kind == "class"
    assert found["A"].parameters == {"x": 2, "a": 4, "b": 4}


def test_owner_class_methods_are_public_only(cc, tmp_path):
    found = owned(cc, tmp_path, "export class A { go(x: number) {} private hide() {} protected guard() {} #s() {} _u() {} constructor() {} }")
    assert set(found) == {"A", "A.go"}
    assert found["A.go"].kind == "method" and set(found["A.go"].parameters) == {"x"}


def test_owner_exported_interface_and_alias_are_classes(cc, tmp_path):
    found = owned(cc, tmp_path, "export interface I { a: number }\nexport type T = { b: string };")
    assert found["I"].kind == "class" and found["I"].parameters == {"a": 1}
    assert found["T"].kind == "class" and found["T"].parameters == {"b": 2}


def test_owner_exported_enum_has_no_parameters(cc, tmp_path):
    found = owned(cc, tmp_path, "export enum E { A }")
    assert found["E"].kind == "class" and found["E"].parameters == {}


def test_owner_default_export_class(cc, tmp_path):
    found = owned(cc, tmp_path, "export default class Main { go() {} }")
    assert set(found) == {"Main", "Main.go"}


def test_owner_skips_unparsable_file(cc, tmp_path):
    (tmp_path / "bad.ts").write_bytes(b"\xff\xfe\x00")
    assert cc.owners(tmp_path, ["bad.ts"]) == {}


def command_names(cc, top: Path, sources: dict[str, str], listed: list[str] | None = None) -> set[str]:
    files = write(top, sources)
    return cc.command_names(top, listed if listed is not None else list(sources), files)


def test_command_call_gives_first_word_of_its_string(cc, tmp_path):
    found = command_names(cc, tmp_path, {"a.ts": "program.command('rewind <id>').action(run);"})
    assert found == {"rewind"}


def test_command_call_with_a_variable_gives_nothing(cc, tmp_path):
    assert command_names(cc, tmp_path, {"a.ts": "program.command(name);"}) == set()


def test_manifest_bin_object_gives_each_key(cc, tmp_path):
    sources = {"package.json": json.dumps({"name": "x", "bin": {"one": "a.js", "two": "b.js"}}), "src/a.ts": "export const a = 1;"}
    assert command_names(cc, tmp_path, sources) == {"one", "two"}


def test_manifest_bin_string_gives_the_unscoped_package_name(cc, tmp_path):
    sources = {"package.json": json.dumps({"name": "@acme/tool", "bin": "cli.js"}), "a.ts": "export const a = 1;"}
    assert command_names(cc, tmp_path, sources) == {"tool"}


def test_manifest_of_another_folder_is_not_read(cc, tmp_path):
    sources = {"other/package.json": json.dumps({"bin": {"x": "a.js"}}), "src/a.ts": "export const a = 1;"}
    assert command_names(cc, tmp_path, sources) == set()


def test_manifest_that_does_not_parse_is_skipped(cc, tmp_path):
    sources = {"package.json": "{not json", "a.ts": "export const a = 1;"}
    assert command_names(cc, tmp_path, sources) == set()


def test_manifest_in_a_subfolder_names_files_beneath_it(cc, tmp_path):
    sources = {"app/package.json": json.dumps({"bin": {"go": "x.js"}}), "app/src/a.ts": "export const a = 1;"}
    assert command_names(cc, tmp_path, sources) == {"go"}
