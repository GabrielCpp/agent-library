"""What the go reader gives the contract findings, read straight from small source files."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import ModuleType

import pytest

HOOK = Path(__file__).resolve().parent.parent


@pytest.fixture
def cc(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(HOOK))
    return importlib.import_module("contract_code")


def write(top: Path, files: dict[str, str]) -> list[str]:
    for rel, source in files.items():
        (top / rel).parent.mkdir(parents=True, exist_ok=True)
        (top / rel).write_text(source, encoding="utf-8")
    return list(files)


def parameters_of(cc: ModuleType, top: Path, source: str, key: str) -> set[frozenset[str]]:
    code = cc.read_code(top, write(top, {"a.go": source}))
    return {parameters for _, parameters in code.callables[key]}


def test_function_parameters_group_names_and_skip_unnamed(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\nfunc Run(a, b int, c string) {}\n"
    assert parameters_of(cc, tmp_path, source, "Run") == {frozenset({"a", "b", "c"})}


def test_variadic_parameter_is_its_name(cc: ModuleType, tmp_path: Path) -> None:
    assert parameters_of(cc, tmp_path, "package a\nfunc Run(args ...string) {}\n", "Run") == {frozenset({"args"})}


def test_unnamed_parameter_is_skipped(cc: ModuleType, tmp_path: Path) -> None:
    assert parameters_of(cc, tmp_path, "package a\nfunc Run(x int, int) {}\n", "Run") == {frozenset({"x"})}


def test_method_is_recorded_without_its_receiver(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype S struct{}\nfunc (s *S) Step(depth int) {}\n"
    assert parameters_of(cc, tmp_path, source, "Step") == {frozenset({"depth"})}


def test_struct_without_constructor_takes_exported_fields(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype Step struct {\n\tDepth, Width int\n\tname string\n\tBase\n}\n"
    assert parameters_of(cc, tmp_path, source, "Step") == {frozenset({"Depth", "Width"})}


def test_struct_with_constructor_takes_its_parameters(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype Step struct{ Depth int }\nfunc NewStep(limit int) *Step { return nil }\n"
    assert parameters_of(cc, tmp_path, source, "Step") == {frozenset({"limit"})}


def test_interface_is_a_callable_without_parameters(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype Runner interface {\n\tRun(depth int)\n}\n"
    assert parameters_of(cc, tmp_path, source, "Runner") == {frozenset()}


def test_interface_methods_are_its_methods(cc: ModuleType, tmp_path: Path) -> None:
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": "package a\ntype Runner interface {\n\tRun()\n\tstop()\n}\n"}))
    assert code.methods == {"a.go:2": frozenset({"Run"})}


def test_public_methods_exclude_lower_case_ones(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype S struct{}\nfunc (s S) Run() {}\nfunc (s *S) stop() {}\n"
    assert cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).methods == {"a.go:2": frozenset({"Run"})}


def test_methods_include_those_of_an_embedded_struct(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype Base struct{}\nfunc (b *Base) Start() {}\ntype S struct {\n\tBase\n}\nfunc (s S) Run() {}\n"
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": source}))
    assert code.methods["a.go:4"] == frozenset({"Start", "Run"})


def test_generic_receiver_owns_the_method(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype G[T any] struct{ F T }\nfunc (g *G[T]) Run() {}\n"
    assert cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).methods == {"a.go:2": frozenset({"Run"})}


def test_state_findings_see_the_methods(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype Step struct{ Depth int }\nfunc (s Step) Run() {}\nfunc (s Step) Halt() {}\n"
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": source}))
    found = cc.state_findings("page", ["Run"], {"Step": ["Depth"]}, set(), code)
    assert len(found) == 1
    assert "`Halt`" in found[0]


def test_item_findings_hold_a_go_function_to_its_parameters(cc: ModuleType, tmp_path: Path) -> None:
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": "package a\nfunc Run(depth int, width int) {}\n"}))
    assert cc.item_findings("page", "Run", "(depth)", ["depth"], code)
    assert not cc.item_findings("page", "Run", "(depth, width)", ["depth", "width"], code)


def test_names_and_literals_are_read(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() { Marker("text", `raw`, "") }\n'
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": source}))
    assert {"Run", "Marker"} <= code.names
    assert {"text", "raw", ""} <= code.literals


def test_a_test_file_is_never_read(cc: ModuleType, tmp_path: Path) -> None:
    code = cc.read_code(tmp_path, write(tmp_path, {"a_test.go": 'package a\nfunc Hidden() { os.Getenv("HIDDEN") }\n'}))
    assert code.callables == {}
    assert code.environment == {}


def test_a_file_that_does_not_parse_cleanly_does_not_raise(cc: ModuleType, tmp_path: Path) -> None:
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": "package a\nfunc Good(x int) {}\nfunc Bad( {{{\n"}))
    assert "Good" in code.callables


def test_flag_package_call_is_a_flag(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() {\n\tflag.StringVar(&x, "depth", "", "")\n\tflag.Bool("quiet", false, "")\n}\n'
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": source}))
    assert code.flags == {"--depth": "a.go:3", "--quiet": "a.go:4"}


def test_pflag_shorthand_takes_the_long_name(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() {\n\tpflag.StringP("depth", "d", "", "")\n}\n'
    assert set(cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).flags) == {"--depth"}


def test_flags_call_on_a_command_is_a_flag(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() {\n\tcmd.Flags().Int("depth", 1, "")\n\tcmd.PersistentFlags().BoolVarP(&q, "quiet", "q", false, "")\n}\n'
    assert set(cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).flags) == {"--depth", "--quiet"}


def test_variable_assigned_from_a_flag_set_is_a_flag_receiver(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() {\n\tfs := flag.NewFlagSet("x", 0)\n\tvar pf = cmd.Flags()\n\tfs.Duration("wait", 0, "")\n\tpf.String("to", "", "")\n}\n'
    assert set(cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).flags) == {"--wait", "--to"}


def test_call_on_another_receiver_is_not_a_flag(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() {\n\tother.String("depth", "", "")\n\tfs := make()\n\tfs.Int("width", 1, "")\n}\n'
    assert cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).flags == {}


def test_a_name_outside_the_listed_kinds_is_not_a_flag(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() {\n\tflag.Parse("depth")\n\tflag.Lookup("width")\n}\n'
    assert cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).flags == {}


def test_first_read_of_a_flag_keeps_its_place(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() {\n\tflag.Int("depth", 1, "")\n\tflag.Int("depth", 2, "")\n}\n'
    assert cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).flags == {"--depth": "a.go:3"}


def test_surface_findings_refuse_an_unstated_flag(cc: ModuleType, tmp_path: Path) -> None:
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": 'package a\nfunc Run() { flag.Int("depth", 1, "") }\n'}))
    assert cc.surface_findings("sys", "no flags here", code)
    assert not cc.surface_findings("sys", "the flag --depth", code)


def test_getenv_and_lookupenv_are_environment_reads(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package a\nfunc Run() {\n\tos.Getenv("CODER_DEPTH")\n\t_, _ = os.LookupEnv("CODER_WIDTH")\n}\n'
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": source}))
    assert code.environment == {"CODER_DEPTH": "a.go:3", "CODER_WIDTH": "a.go:4"}


def test_surface_findings_refuse_an_unstated_variable(cc: ModuleType, tmp_path: Path) -> None:
    code = cc.read_code(tmp_path, write(tmp_path, {"a.go": 'package a\nfunc Run() { os.Getenv("CODER_DEPTH") }\n'}))
    assert cc.surface_findings("sys", "nothing", code)
    assert not cc.surface_findings("sys", "CODER_DEPTH", code)


def test_inherited_stays_empty(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype Base struct{ X int }\ntype S struct {\n\tBase\n}\n"
    assert cc.read_code(tmp_path, write(tmp_path, {"a.go": source})).inherited == {}


def test_owners_of_a_function_and_its_parameter_lines(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\nfunc Run(depth int,\n\t_ignored int, _ string) {}\nfunc hidden() {}\n"
    owned = cc.owners(tmp_path, write(tmp_path, {"a.go": source}))
    assert list(owned) == ["Run"]
    assert (owned["Run"].kind, owned["Run"].where, owned["Run"].parameters) == ("function", "a.go", {"depth": 2})


def test_owners_of_a_type_hold_fields_and_constructor_parameters(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype Step struct {\n\tDepth int\n\tname string\n\tBase\n}\nfunc NewStep(limit int, _x int) *Step { return nil }\n"
    owned = cc.owners(tmp_path, write(tmp_path, {"a.go": source}))
    assert owned["Step"].kind == "class"
    assert owned["Step"].parameters == {"Depth": 3, "limit": 7}


def test_owners_of_a_method_are_keyed_by_type_and_name(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype Step struct{}\nfunc (s *Step) Run(depth int) {}\nfunc (s *Step) stop() {}\n"
    owned = cc.owners(tmp_path, write(tmp_path, {"a.go": source}))
    assert (owned["Step.Run"].kind, owned["Step.Run"].parameters) == ("method", {"depth": 3})
    assert "Step.stop" not in owned


def test_owners_leave_out_private_types_and_their_methods(cc: ModuleType, tmp_path: Path) -> None:
    source = "package a\ntype step struct{ Depth int }\nfunc (s step) Run() {}\n"
    assert cc.owners(tmp_path, write(tmp_path, {"a.go": source})) == {}


def test_commands_name_a_main_package_folder(cc: ModuleType, tmp_path: Path) -> None:
    files = write(tmp_path, {"cmd/rewind/main.go": "package main\nfunc main() {}\n", "lib/x.go": "package lib\n"})
    assert cc.command_names(tmp_path, files, files) == {"rewind"}


def test_commands_skip_a_main_package_at_the_root(cc: ModuleType, tmp_path: Path) -> None:
    files = write(tmp_path, {"main.go": "package main\nfunc main() {}\n"})
    assert cc.command_names(tmp_path, files, files) == set()


def test_commands_take_the_first_word_of_use(cc: ModuleType, tmp_path: Path) -> None:
    source = 'package lib\nvar c = &cobra.Command{Use: "rewind [flags]"}\nvar d = Spec{Name: "other words"}\n'
    files = write(tmp_path, {"lib/x.go": source})
    assert cc.command_names(tmp_path, files, files) == {"rewind"}
