"""What the two shapes beside the comment rule refuse, and the shapes they must let through.

Every case builds its own project under `tmp_path`, as the comment guard's cases do.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from payloads import edit as _edit
from payloads import write as _write

FOLDER = Path(__file__).resolve().parents[1]


SLEEPING_TEST = "import time\n\n\ndef test_it():\n    start()\n    time.sleep(0.5)\n    assert done()\n"


@pytest.mark.parametrize(
    "call",
    ["time.sleep(0.5)", "sleep(seconds)", "await asyncio.sleep(1)", "page.wait_for_timeout(200)"],
)
def test_denies_a_clock_wait_in_a_python_test(guard: Any, project: Path, call: str) -> None:
    body = f"async def test_it(page, seconds):\n    {call}\n    assert done()\n"
    reason = guard.hook_decision(_write(project / "tests" / "test_a.py", body))
    assert reason is not None
    assert "clock wait" in reason
    assert call in reason


def test_a_test_file_is_known_by_its_name_outside_a_tests_folder(guard: Any, project: Path) -> None:
    assert guard.hook_decision(_write(project / "src" / "test_a.py", SLEEPING_TEST)) is not None
    assert guard.hook_decision(_write(project / "src" / "conftest.py", SLEEPING_TEST)) is not None


def test_allows_a_sleep_in_product_code(guard: Any, project: Path) -> None:
    body = "import time\n\n\ndef backoff():\n    time.sleep(0.5)\n"
    assert guard.hook_decision(_write(project / "src" / "retry.py", body)) is None


def test_allows_a_pause_that_paces_a_poll_loop(guard: Any, project: Path) -> None:
    body = (
        "import time\n\n\ndef wait_until(condition, deadline):\n"
        "    while not condition():\n        assert time.monotonic() < deadline\n"
        "        time.sleep(0.01)\n"
    )
    assert guard.hook_decision(_write(project / "tests" / "support.py", body)) is None


def test_a_function_defined_inside_a_loop_is_not_paced_by_it(guard: Any, project: Path) -> None:
    body = (
        "import time\n\nfor case in CASES:\n"
        "    def test_case():\n        time.sleep(1)\n"
    )
    assert guard.hook_decision(_write(project / "tests" / "test_b.py", body)) is not None


def test_allows_a_zero_sleep_that_only_yields(guard: Any, project: Path) -> None:
    body = "import asyncio\n\n\nasync def test_it():\n    await asyncio.sleep(0)\n"
    assert guard.hook_decision(_write(project / "tests" / "test_c.py", body)) is None


def test_allows_a_sleep_inside_a_string(guard: Any, project: Path) -> None:
    body = 'CHILD = "import time; time.sleep(60)"\n\n\ndef test_it():\n    run(CHILD)\n'
    assert guard.hook_decision(_write(project / "tests" / "test_d.py", body)) is None


def test_an_edit_is_judged_on_the_whole_file(guard: Any, project: Path) -> None:
    target = project / "tests" / "test_e.py"
    target.write_text(SLEEPING_TEST, encoding="utf-8")
    assert guard.hook_decision(_edit(target, "start()", "begin()")) is None
    assert guard.hook_decision(_edit(target, "time.sleep(0.5)", "time.sleep(2)")) is None
    assert guard.hook_decision(_edit(target, "    time.sleep(0.5)\n", "")) is None
    grown = _edit(target, "start()", "start()\n    time.sleep(1)")
    assert guard.hook_decision(grown) is not None


def test_an_edit_that_adds_a_pause_inside_an_existing_loop_passes(guard: Any, project: Path) -> None:
    target = project / "tests" / "test_f.py"
    target.write_text("def wait(ready):\n    while not ready():\n        pass\n", encoding="utf-8")
    assert guard.hook_decision(_edit(target, "        pass", "        time.sleep(0.01)")) is None


def test_rewriting_a_file_that_already_sleeps_passes(guard: Any, project: Path) -> None:
    target = project / "tests" / "test_g.py"
    target.write_text(SLEEPING_TEST, encoding="utf-8")
    assert guard.hook_decision(_write(target, SLEEPING_TEST.replace("done", "finished"))) is None


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("a.spec.ts", "await page.waitForTimeout(500);"),
        ("a.spec.ts", "await expect(page.getByRole('heading')).toBeVisible({ timeout: 30_000 });"),
        ("a.spec.ts", "await expect(page).toHaveURL(url, { timeout: LANDING_TIMEOUT });"),
        ("a.spec.ts", "test.slow();"),
        ("a.spec.ts", "test.setTimeout(TEST_TIMEOUT_MS);"),
        ("a.spec.ts", "test.setTimeout(3 * 60 * 1000);"),
        ("a.spec.ts", "page.setDefaultTimeout(60_000);"),
        ("a.test.ts", "await new Promise((resolve) => setTimeout(resolve, 500));"),
        ("a_test.go", "time.Sleep(2 * time.Second)"),
        ("ATest.kt", "Thread.sleep(500)"),
        ("a_test.dart", "await Future.delayed(const Duration(seconds: 1));"),
    ],
)
def test_denies_a_clock_wait_spelled_in_another_language(
    guard: Any, project: Path, name: str, line: str
) -> None:
    reason = guard.hook_decision(_write(project / "src" / name, f"{line}\n"))
    assert reason is not None
    assert "clock wait" in reason


def test_allows_a_timer_that_is_not_a_wait(guard: Any, project: Path) -> None:
    body = "setTimeout(() => button.click(), 0);\nvi.advanceTimersByTime(500);\n"
    assert guard.hook_decision(_write(project / "src" / "a.test.ts", body)) is None


def test_a_heredoc_that_writes_a_sleeping_test_is_denied(guard: Any, project: Path) -> None:
    command = f"cat > {project}/tests/test_h.py <<'EOF'\n{SLEEPING_TEST}EOF"
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    assert guard.hook_decision(payload) is not None


def test_a_patch_that_adds_a_pause_to_a_test_is_denied(guard: Any, project: Path) -> None:
    patch = (
        "*** Begin Patch\n"
        f"*** Update File: {project}/tests/test_i.py\n"
        "@@\n     start()\n+    time.sleep(1)\n     assert done()\n"
        "*** End Patch\n"
    )
    payload = {"tool_name": "apply_patch", "tool_input": {"command": patch}}
    assert guard.hook_decision(payload) is not None


@pytest.mark.parametrize(
    "statement",
    [
        "sys.path.insert(0, str(HERE))",
        "sys.path.append(str(HERE))",
        'os.environ["MODE"] = "test"',
        'os.environ.setdefault("MODE", "test")',
        "os.chdir(HERE)",
        "atexit.register(close)",
        "signal.signal(signal.SIGTERM, stop)",
        "logging.basicConfig(level=logging.INFO)",
        'del os.environ["MODE"]',
    ],
)
def test_denies_a_load_time_effect(guard: Any, project: Path, statement: str) -> None:
    body = f"import os\nimport sys\n\nHERE = 1\n{statement}\n"
    for target in (project / "src" / "tool.py", project / "tests" / "conftest.py"):
        reason = guard.hook_decision(_write(target, body))
        assert reason is not None
        assert "load-time effect" in reason
        assert statement in reason


def test_denies_a_load_time_effect_under_a_top_level_branch(guard: Any, project: Path) -> None:
    body = "import sys\n\ntry:\n    import fast\nexcept ImportError:\n    sys.path.append('vendor')\n"
    assert guard.hook_decision(_write(project / "src" / "a.py", body)) is not None
    decorated = "import atexit\n\n\n@atexit.register\ndef close():\n    pass\n"
    assert guard.hook_decision(_write(project / "src" / "b.py", decorated)) is not None


def test_allows_the_effect_inside_a_function_or_the_entry_block(guard: Any, project: Path) -> None:
    body = (
        "import logging\nimport os\nimport sys\n\n\n"
        "def main():\n    logging.basicConfig(level=logging.INFO)\n    os.chdir('/')\n\n\n"
        'if __name__ == "__main__":\n    sys.path.insert(0, ".")\n    main()\n'
    )
    assert guard.hook_decision(_write(project / "src" / "cli.py", body)) is None


def test_allows_a_module_that_builds_its_own_values(guard: Any, project: Path) -> None:
    body = (
        "import logging\nimport os\nimport re\n\n"
        "LOG = logging.getLogger(__name__)\nPATTERN = re.compile('a+')\n"
        "HOME = os.environ.get('HOME')\nTABLE = {}\nTABLE.update(a=1)\n"
        "pytest.importorskip('playwright')\n"
    )
    assert guard.hook_decision(_write(project / "src" / "values.py", body)) is None


def test_an_edit_inside_a_function_is_not_read_as_top_level(guard: Any, project: Path) -> None:
    target = project / "src" / "cli.py"
    target.write_text("import os\n\n\ndef main():\n    run()\n", encoding="utf-8")
    assert guard.hook_decision(_edit(target, "    run()", "    os.chdir('/')\n    run()")) is None
    top = _edit(target, "import os\n", "import os\nos.chdir('/')\n")
    assert guard.hook_decision(top) is not None


def test_a_file_that_already_acts_on_load_stays_editable(guard: Any, project: Path) -> None:
    target = project / "src" / "old.py"
    target.write_text("import sys\nsys.path.insert(0, 'a')\nX = 1\n", encoding="utf-8")
    assert guard.hook_decision(_edit(target, "X = 1", "X = 2")) is None
    assert guard.hook_decision(_edit(target, "sys.path.insert(0, 'a')\n", "")) is None
    assert guard.hook_decision(_edit(target, "X = 1", "X = 1\nsys.path.append('b')")) is not None


def test_a_file_that_does_not_parse_is_left_alone(guard: Any, project: Path) -> None:
    body = "import sys\nsys.path.insert(0, 'a')\ndef broken(:\n"
    assert guard.hook_decision(_write(project / "src" / "broken.py", body)) is None


def test_the_comment_rule_still_holds_and_is_asked_first(guard: Any, project: Path) -> None:
    body = "# explain the thing\nimport time\ntime.sleep(1)\n"
    reason = guard.hook_decision(_write(project / "tests" / "test_j.py", body))
    assert reason is not None
    assert "explain the thing" in reason


def test_the_comment_switch_leaves_the_other_shapes_on(
    guard: Any, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_NO_COMMENTS_OFF", "1")
    body = "# explain the thing\nX = 1\n"
    assert guard.hook_decision(_write(project / "src" / "a.py", body)) is None
    assert guard.hook_decision(_write(project / "tests" / "test_k.py", SLEEPING_TEST)) is not None
    command = f"cat > {project}/tests/test_l.py <<'EOF'\n{SLEEPING_TEST}EOF"
    assert guard.hook_decision({"tool_name": "Bash", "tool_input": {"command": command}}) is not None


def test_the_whole_guard_switches_off(
    guard: Any, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_FORBIDDEN_SHAPES_OFF", "1")
    body = "# explain the thing\nimport time\ntime.sleep(1)\n"
    assert guard.hook_decision(_write(project / "tests" / "test_m.py", body)) is None


def test_the_installed_command_denies_through_stdin(project: Path) -> None:
    payload = _write(project / "tests" / "test_n.py", SLEEPING_TEST)
    result = subprocess.run(
        [sys.executable, str(FOLDER / "check_forbidden_shapes.py"), "--hook"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 0, result.stderr
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "clock wait" in decision["permissionDecisionReason"]


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("a_test.go", "func TestIt(t *testing.T) {\n\tstart()\n\ttime.Sleep(time.Second)\n}\n"),
        ("src/test/java/AIT.java", "class AIT {\n  void it() throws Exception {\n    Thread.sleep(500);\n  }\n}\n"),
        ("src/test/java/ATest.java", "class ATest {\n  void it() {\n    TimeUnit.SECONDS.sleep(1);\n  }\n}\n"),
        ("ATest.kt", "class ATest {\n  fun it() {\n    Thread.sleep(500)\n  }\n}\n"),
        ("tests/it.rs", "#[test]\nfn it() {\n    std::thread::sleep(Duration::from_secs(1));\n}\n"),
        ("a.test.ts", "it('works', async () => {\n  await sleep(500);\n});\n"),
        ("a.test.ts", "import { setTimeout } from 'timers/promises';\nawait setTimeout(500);\n"),
    ],
)
def test_denies_a_clock_wait_in_each_supported_language(
    guard: Any, project: Path, name: str, body: str
) -> None:
    target = project / "pkg" / name
    reason = guard.hook_decision(_write(target, body))
    assert reason is not None
    assert "clock wait" in reason


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("a_test.go", "func waitFor(ok func() bool) {\n\tfor !ok() {\n\t\ttime.Sleep(time.Millisecond)\n\t}\n}\n"),
        ("a_test.go", "func waitFor(ok func() bool) {\n\tfor !ok() { time.Sleep(time.Millisecond) }\n}\n"),
        ("ATest.java", "class ATest {\n  void await() {\n    while (!ok()) {\n      Thread.sleep(5);\n    }\n  }\n}\n"),
        ("ATest.java", "class ATest {\n  void await() {\n    do {\n      Thread.sleep(5);\n    } while (!ok());\n  }\n}\n"),
        ("ATest.kt", "fun await(ok: () -> Boolean) {\n  while (!ok()) {\n    Thread.sleep(5)\n  }\n}\n"),
        ("tests/it.rs", "fn wait_for(ok: impl Fn() -> bool) {\n    while !ok() {\n        thread::sleep(TICK);\n    }\n}\n"),
        ("a.test.ts", "async function waitFor(ok: () => boolean) {\n  while (!ok()) {\n    await sleep(5);\n  }\n}\n"),
    ],
)
def test_allows_poll_pacing_in_each_supported_language(
    guard: Any, project: Path, name: str, body: str
) -> None:
    assert guard.hook_decision(_write(project / "pkg" / name, body)) is None


def test_a_function_literal_inside_a_loop_is_not_paced_by_it(guard: Any, project: Path) -> None:
    body = (
        "func TestAll(t *testing.T) {\n\tfor _, c := range cases {\n"
        "\t\tt.Run(c.name, func(t *testing.T) {\n\t\t\ttime.Sleep(time.Second)\n\t\t})\n\t}\n}\n"
    )
    assert guard.hook_decision(_write(project / "pkg" / "a_test.go", body)) is not None


def test_a_wait_named_in_a_string_is_not_a_wait(guard: Any, project: Path) -> None:
    body = 'func TestIt(t *testing.T) {\n\trun("sleep(5)")\n}\n'
    assert guard.hook_decision(_write(project / "pkg" / "a_test.go", body)) is None


def test_a_rust_source_file_is_a_test_file_below_its_test_marker(guard: Any, project: Path) -> None:
    product = "fn backoff() {\n    thread::sleep(TICK);\n}\n"
    target = project / "src" / "lib.rs"
    assert guard.hook_decision(_write(target, product)) is None
    tested = product + "\n#[cfg(test)]\nmod tests {\n    #[test]\n    fn it() {\n        thread::sleep(TICK);\n    }\n}\n"
    assert guard.hook_decision(_write(target, tested)) is not None


@pytest.mark.parametrize(
    ("name", "body", "shown"),
    [
        ("a.go", 'func init() {\n\tos.Setenv("MODE", "test")\n}\n', "os.Setenv"),
        ("a.go", "func init() {\n\tif debug {\n\t\tlog.SetOutput(os.Stderr)\n\t}\n}\n", "log.SetOutput"),
        ("a.go", 'var _ = os.Chdir("/")\n', "os.Chdir"),
        ("A.java", 'class A {\n  static {\n    System.setProperty("a", "b");\n  }\n}\n', "System.setProperty"),
        ("A.java", 'class A {\n  static { Locale.setDefault(Locale.ROOT); }\n}\n', "Locale.setDefault"),
        ("A.kt", 'object A {\n  init {\n    System.setProperty("a", "b")\n  }\n}\n', "System.setProperty"),
        ("A.kt", 'val set = System.setProperty("a", "b")\n', "System.setProperty"),
        ("a.rs", "#[ctor]\nfn before_main() {\n    start();\n}\n", "#[ctor]"),
        ("a.ts", 'process.env.MODE = "test";\n', "process.env.MODE"),
        ("a.ts", 'process.on("exit", close);\n', "process.on"),
        ("a.ts", "globalThis.fetch = fake;\n", "globalThis.fetch"),
    ],
)
def test_denies_a_load_time_effect_in_each_supported_language(
    guard: Any, project: Path, name: str, body: str, shown: str
) -> None:
    reason = guard.hook_decision(_write(project / "src" / name, body))
    assert reason is not None
    assert "load-time effect" in reason
    assert shown in reason


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("a.go", 'func main() {\n\tflag.Parse()\n\tos.Setenv("MODE", "run")\n}\n'),
        ("a.go", "func init() {\n\ttable = build()\n}\n"),
        ("A.java", 'class A {\n  public static void main(String[] args) {\n    System.setProperty("a", "b");\n  }\n}\n'),
        ("A.java", "class A {\n  static {\n    TABLE = build();\n  }\n}\n"),
        ("A.kt", 'class A {\n  init {\n    System.setProperty("a", "b")\n  }\n}\n'),
        ("A.kt", 'fun main() {\n  System.setProperty("a", "b")\n}\n'),
        ("a.rs", 'fn main() {\n    std::env::set_var("A", "b");\n}\n'),
        ("a.ts", 'export function start() {\n  process.env.MODE = "run";\n}\n'),
        ("a.ts", 'if (process.env.MODE === "run") {\n  start();\n}\nconst level = process.env.LEVEL;\n'),
        ("vitest.setup.ts", "globalThis.fetch = fake;\n"),
    ],
)
def test_allows_the_same_calls_outside_load_time(
    guard: Any, project: Path, name: str, body: str
) -> None:
    assert guard.hook_decision(_write(project / "src" / name, body)) is None


@pytest.mark.parametrize(
    ("name", "body", "shown"),
    [
        ("a.ts", "const url = new URL((await link.getAttribute('href'))!);\n", "getAttribute('href'))!"),
        ("a.ts", "const id = credentials!.id;\n", "credentials!.id"),
        ("a.tsx", "const first = items![0];\n", "items![0]"),
        ("a.spec.ts", "await run(credentials!);\n", "run(credentials!)"),
        ("a.mts", "const n = map.get(key)! as number;\n", "map.get(key)!"),
    ],
)
def test_denies_a_non_null_assertion_in_typescript(
    guard: Any, project: Path, name: str, body: str, shown: str
) -> None:
    reason = guard.hook_decision(_write(project / "src" / name, body))
    assert reason is not None
    assert "non-null assertion" in reason
    assert shown in reason


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("a.ts", "if (a !== b || c != d) {\n  stop();\n}\n"),
        ("a.ts", "const ok = !flag && !(a || b) && !!value;\n"),
        ("a.ts", "class A {\n  name!: string;\n}\n"),
        ("a.ts", "const message = 'done!';\nconst other = `wait!`;\n"),
        ("a.js", "const id = credentials!.id;\n"),
        ("a.svelte", "<p>Hello world!</p>\n"),
    ],
)
def test_allows_what_is_not_a_non_null_assertion(guard: Any, project: Path, name: str, body: str) -> None:
    assert guard.hook_decision(_write(project / "src" / name, body)) is None


def test_a_file_that_already_holds_a_non_null_assertion_stays_editable(guard: Any, project: Path) -> None:
    target = project / "src" / "a.ts"
    target.write_text("const a = x!.y;\nconst b = 1;\n", encoding="utf-8")
    assert guard.hook_decision(_edit(target, "const b = 1;", "const b = 2;")) is None
    assert guard.hook_decision(_edit(target, "const b = 1;", "const b = z!.w;")) is not None
    assert guard.hook_decision(_edit(target, "x!.y", "x?.y")) is None


def _repo(root: Path, name: str, text: str) -> Path:
    spec = root / "tests" / name
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    return spec


def test_after_denies_a_timeout_a_script_wrote_into_a_spec(guard: Any, tmp_path: Path) -> None:
    spec = _repo(tmp_path, "a.spec.ts", "await expect(page).toBeVisible();\n")
    spec.write_text("await expect(page).toBeVisible({ timeout: 30_000 });\n", encoding="utf-8")
    reason = guard.after_decision({"cwd": str(tmp_path), "tool_name": "Bash"})
    assert reason is not None
    assert "root-cause" in reason


def test_after_denies_a_timeout_in_a_new_untracked_spec(guard: Any, tmp_path: Path) -> None:
    _repo(tmp_path, "a.spec.ts", "const a = 1;\n")
    (tmp_path / "tests" / "b.spec.ts").write_text("test.slow();\n", encoding="utf-8")
    assert guard.after_decision({"cwd": str(tmp_path), "tool_name": "Bash"}) is not None


def test_after_allows_a_worktree_whose_shapes_did_not_grow(guard: Any, tmp_path: Path) -> None:
    spec = _repo(tmp_path, "a.spec.ts", "await expect(page).toBeVisible({ timeout: 5_000 });\n")
    spec.write_text("await expect(page).toBeVisible({ timeout: 5_000 });\nconst b = 2;\n", encoding="utf-8")
    assert guard.after_decision({"cwd": str(tmp_path), "tool_name": "Bash"}) is None


def test_after_ignores_a_timeout_in_a_file_that_is_not_a_test(guard: Any, tmp_path: Path) -> None:
    _repo(tmp_path, "a.spec.ts", "const a = 1;\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "client.ts").write_text("fetch(url, { timeout: 30_000 });\n", encoding="utf-8")
    assert guard.after_decision({"cwd": str(tmp_path), "tool_name": "Bash"}) is None


def test_after_allows_when_stop_hook_is_already_active(guard: Any, tmp_path: Path) -> None:
    spec = _repo(tmp_path, "a.spec.ts", "await expect(page).toBeVisible();\n")
    spec.write_text("await expect(page).toBeVisible({ timeout: 30_000 });\n", encoding="utf-8")
    assert guard.after_decision({"cwd": str(tmp_path), "stop_hook_active": True}) is None


def _shell(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_use_id": "toolu_1", "cwd": str(cwd), "tool_input": {"command": command}}


@pytest.mark.parametrize(
    "command",
    ["cd {repo} && python3 write.py", "python3 write.py; git -C {repo} status", "cd {repo}/tests; node write.js"],
)
def test_a_timeout_a_script_wrote_is_denied_once_the_command_ran(
    guard: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    monkeypatch.setattr(guard, "SNAPSHOTS", tmp_path / "snapshots")
    repo = tmp_path / "repo"
    spec = _repo(repo, "a.spec.ts", "await expect(page).toBeVisible();\n")
    elsewhere = tmp_path / "session"
    elsewhere.mkdir()
    payload = _shell(command.format(repo=repo), elsewhere)
    assert guard.hook_decision(payload) is None
    spec.write_text("await expect(page).toBeVisible({ timeout: 30_000 });\n", encoding="utf-8")
    reason = guard.tool_after_decision(payload)
    assert reason is not None
    assert "clock wait" in reason


def test_a_timeout_held_before_the_command_ran_is_not_its_doing(
    guard: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard, "SNAPSHOTS", tmp_path / "snapshots")
    spec = _repo(tmp_path, "a.spec.ts", "await expect(page).toBeVisible();\n")
    spec.write_text("await expect(page).toBeVisible({ timeout: 30_000 });\n", encoding="utf-8")
    payload = _shell(f"cd {tmp_path} && python3 tidy.py", tmp_path)
    assert guard.hook_decision(payload) is None
    spec.write_text("await expect(page).toBeVisible({ timeout: 30_000 });\nconst b = 2;\n", encoding="utf-8")
    assert guard.tool_after_decision(payload) is None


def test_a_command_that_wrote_no_shape_is_allowed(guard: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard, "SNAPSHOTS", tmp_path / "snapshots")
    _repo(tmp_path, "a.spec.ts", "await expect(page).toBeVisible();\n")
    payload = _shell(f"cd {tmp_path} && git status", tmp_path)
    assert guard.hook_decision(payload) is None
    assert guard.tool_after_decision(payload) is None


def test_hyphenated_tool_use_id_snapshots_and_traversal_is_rejected(
    guard: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard, "SNAPSHOTS", tmp_path / "snapshots")
    repo = tmp_path / "repo"
    spec = _repo(repo, "a.spec.ts", "await expect(page).toBeVisible();\n")
    payload = _shell(f"cd {repo} && python3 rewrite.py", tmp_path)
    payload["tool_use_id"] = "call-123e4567-e89b-12d3-a456-426614174000"
    assert guard.hook_decision(payload) is None
    assert (tmp_path / "snapshots" / f"{payload['tool_use_id']}.json").is_file()
    spec.write_text("await expect(page).toBeVisible({ timeout: 30_000 });\n", encoding="utf-8")
    reason = guard.tool_after_decision(payload)
    assert reason is not None
    assert "clock wait" in reason
    assert guard._snapshot_path({"tool_use_id": "../escape"}) is None
    assert guard._snapshot_path({"tool_use_id": ".hidden"}) is None


def test_a_denial_asks_for_the_root_cause_skill(guard: Any, project: Path) -> None:
    reason = guard.hook_decision(_write(project / "tests" / "test_x.py", SLEEPING_TEST))
    assert reason is not None
    assert "`root-cause` skill" in reason


@pytest.mark.parametrize(
    "line",
    [
        "const SEEK_MATCH_TOLERANCE = 0.5;",
        "const epsilon: number = 0.1;",
        "return Math.abs(player.currentTime() - target) <= SEEK_TOLERANCE;",
        "if abs(a - b) < MATCH_EPSILON:",
    ],
)
def test_denies_a_tolerance_match_in_product_code(guard: Any, project: Path, line: str) -> None:
    reason = guard.hook_decision(_write(project / "src" / "player.ts", f"{line}\n"))
    assert reason is not None
    assert "tolerance match" in reason


def test_allows_a_tolerance_in_a_test_file(guard: Any, project: Path) -> None:
    body = "const TOLERANCE = 0.01;\nexpect(Math.abs(a - b)).toBeLessThan(TOLERANCE);\n"
    assert guard.hook_decision(_write(project / "tests" / "close.test.ts", body)) is None


def test_allows_a_tolerance_that_was_already_in_the_file(guard: Any, project: Path) -> None:
    path = project / "src" / "player.ts"
    path.write_text("const FRAME_TOLERANCE = 0.2;\nlet a = 1;\n", encoding="utf-8")
    assert guard.hook_decision(_edit(path, "let a = 1;", "let a = 2;")) is None


def test_denies_a_second_tolerance_in_a_file_that_has_one(guard: Any, project: Path) -> None:
    path = project / "src" / "player.ts"
    path.write_text("const FRAME_TOLERANCE = 0.2;\nlet a = 1;\n", encoding="utf-8")
    reason = guard.hook_decision(_edit(path, "let a = 1;", "const SEEK_TOLERANCE = 0.5;"))
    assert reason is not None


def test_allows_a_tolerance_word_in_a_string(guard: Any, project: Path) -> None:
    body = 'const label = "TOLERANCE = 1";\n'
    assert guard.hook_decision(_write(project / "src" / "label.ts", body)) is None


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("a.ts", "function hasPlayheadMoved(): boolean {\n    return player.seeking();\n}\n"),
        ("a.ts", "const moved = () => player.seeking();\n"),
        ("a.ts", "export const open = async (id: string) => {\n  return await api.open(id);\n};\n"),
        ("a.js", "function f(a, b) { return g(a, b); }\n"),
        ("a.go", "func moved() bool {\n\treturn player.Seeking()\n}\n"),
        ("a.rs", "fn moved() -> bool {\n    player.seeking()\n}\n"),
        ("a.java", "public boolean moved() {\n    return player.seeking();\n}\n"),
        ("a.kt", "fun moved(): Boolean {\n    return player.seeking()\n}\n"),
        ("a.py", "def moved():\n    return player.seeking()\n"),
        ("a.py", "class A:\n    def f(self, a, b):\n        return g(a, b)\n"),
        ("a.go", "func f(a, b int, c string) int {\n\treturn g(a, b, c)\n}\n"),
        ("a.java", "int f(final List<String> a, int... b) {\n    return g(a, b);\n}\n"),
        ("a.kt", "fun f(a: Map<String, Int>, b: Int): Int {\n    return g(a, b)\n}\n"),
        ("a.rs", "fn f(a: Vec<i32>, b: i32) -> i32 {\n    g(a, b)\n}\n"),
        ("a.ts", "function f(a: number = 1, ...rest: number[]) {\n    return g(a, ...rest);\n}\n"),
        ("a.py", "async def moved(x, *rest, k=None):\n    return await player.seek(x, *rest, k=k)\n"),
        ("a.py", "def run(x):\n    \"\"\"Doc.\"\"\"\n    other(x)\n"),
    ],
)
def test_denies_a_forwarding_function(guard: Any, project: Path, name: str, body: str) -> None:
    reason = guard.hook_decision(_write(project / "src" / name, body))
    assert reason is not None
    assert "forwarding function" in reason


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("a.ts", "function f(): boolean {\n    return player.seeking() && ready;\n}\n"),
        ("a.ts", "function f() {\n    return player.seek(0);\n}\n"),
        ("a.ts", "function f(x: number) {\n    return g(h(x));\n}\n"),
        ("a.ts", "function f() {\n    log();\n    return g();\n}\n"),
        ("a.ts", "const f = (x: number) => g(x) + 1;\n"),
        ("a.ts", "function f() {\n    if (ready) { return g(); }\n}\n"),
        ("a.ts", "class A extends B {\n  constructor(x: number) {\n    super(x);\n  }\n}\n"),
        ("a.ts", "function f() {\n    return new Foo(x);\n}\n"),
        ("a.ts", "items.map((x) => { return g(x); });\n"),
        ("a.ts", "function f() {\n    return f();\n}\n"),
        ("a.ts", "function f(a: number, b: number) {\n    return g(b, a);\n}\n"),
        ("a.ts", "function f(a: number, b: number) {\n    return g(a);\n}\n"),
        ("a.ts", "function f(a: number) {\n    return g(a, a);\n}\n"),
        ("a.ts", "function f(a: number) {\n    return g();\n}\n"),
        ("a.ts", "const f = (a: number) => g();\n"),
        ("a.go", "func f(a int, b int) int {\n\treturn g(b, a)\n}\n"),
        ("a.java", "int f(int a, int b) {\n    return g(a);\n}\n"),
        ("a.kt", "fun f(a: Int, b: Int): Int {\n    return g(b, a)\n}\n"),
        ("a.rs", "fn f(a: i32, b: i32) -> i32 {\n    g(a)\n}\n"),
        ("a.py", "def f(a, b):\n    return g(b, a)\n"),
        ("a.py", "def f(a, b):\n    return g(a)\n"),
        ("a.py", "def f(a):\n    return g()\n"),
        ("a.py", "def f(a, *, k):\n    return g(a)\n"),
        ("a.py", "def f(a, k=None):\n    return g(a, k=k)\n"),
        ("a.ts", "class A {\n  moved(): boolean {\n    return this.player.seeking();\n  }\n}\n"),
        ("a.js", "const o = {\n  moved() {\n    return player.seeking();\n  },\n};\n"),
        ("a.go", "func (r *Repo) String() string {\n\treturn r.name.String()\n}\n"),
        ("a.rs", "impl Display for A {\n    fn fmt(&self, f: F) -> R {\n        self.0.fmt(f)\n    }\n}\n"),
        ("a.rs", "impl A {\n    fn moved(&self) -> bool {\n        player.seeking()\n    }\n}\n"),
        ("a.java", "class A {\n    @Override\n    public boolean moved() {\n        return player.seeking();\n    }\n}\n"),
        ("a.kt", "class A {\n    override fun moved(): Boolean {\n        return player.seeking()\n    }\n}\n"),
        ("a.go", "func f() bool {\n\tif ok { return g() }\n\treturn h()\n}\n"),
        ("a.go", "func f() int {\n\tif As(err, &code) { return code.Status() }\n\treturn 0\n}\n"),
        ("a.ts", "function f() {\n    if (check(x)) { return y.z(x); }\n}\n"),
        ("a.py", "def f(x):\n    return g(x + 1)\n"),
        ("a.py", "def f():\n    return g(CONSTANT)\n"),
        ("a.ts", "function f() {\n    return g(outer);\n}\n"),
        ("a.py", "def f(x):\n    return g(x).y()\n"),
        ("a.py", "def f():\n    return g('a')\n"),
        ("a.py", "def f(x):\n    log()\n    return g(x)\n"),
        ("a.py", "@property\ndef f(self):\n    return self.g()\n"),
        ("a.py", "class A:\n    def __repr__(self):\n        return repr(self.x)\n"),
        ("a.py", "class A(B):\n    def f(self, x):\n        return super().f(x)\n"),
    ],
)
def test_allows_a_function_that_adds_logic(guard: Any, project: Path, name: str, body: str) -> None:
    assert guard.hook_decision(_write(project / "src" / name, body)) is None


def test_allows_a_forwarder_that_was_already_in_the_file(guard: Any, project: Path) -> None:
    path = project / "src" / "a.ts"
    path.write_text("function f() {\n    return g();\n}\n", encoding="utf-8")
    edited = _edit(path, "function f() {\n    return g();\n}", "function f() {\n    return h();\n}")
    assert guard.hook_decision(edited) is None


def test_denies_a_second_forwarder_in_a_file_that_has_one(guard: Any, project: Path) -> None:
    path = project / "src" / "a.ts"
    path.write_text("function f() {\n    return g();\n}\n", encoding="utf-8")
    body = "function f() {\n    return g();\n}\nfunction k() {\n    return m();\n}\n"
    assert guard.hook_decision(_write(path, body)) is not None


def test_allows_forwarding_func_in_export_test_go_only(guard: Any, project: Path) -> None:
    body = "package calc\n\nfunc Parse(s string) int {\n\treturn parse(s)\n}\n"
    assert guard.hook_decision(_write(project / "pkg" / "export_test.go", body)) is None
    assert guard.hook_decision(_write(project / "pkg" / "calc.go", body)) is not None
