"""Kotlin reader tests for design-guard."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _guard_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(HOOK))


def test_public_types_reads_public_kotlin_declarations() -> None:
    public_types = importlib.import_module("public_types").public_types
    source = """
package app.example

data class Profile(val name: String)
interface Store
sealed interface UiState
object Registry
typealias UserId = String
enum class Mode { LOCAL, CLOUD }
private class HiddenHelper
protected class GuardedHelper
private typealias HiddenId = String
"""
    assert public_types(".kt", source) == {"Profile", "Store", "UiState", "Registry", "UserId", "Mode"}


def test_read_collects_callables_methods_inheritance_and_env(tmp_path: Path) -> None:
    code_model = importlib.import_module("code_model")
    contract_kotlin = importlib.import_module("contract_kotlin")
    src = tmp_path / "Profile.kt"
    src.write_text(
        """
package app.example

interface BaseFlow {
    fun open(): Unit
}

class ProfileFlow(val userId: String, val draft: Boolean = false) : BaseFlow {
    val active: Boolean = true
    private val secret: String = "x"
    override fun open() {}
    fun save(force: Boolean): Boolean = force
    private fun internalStep() {}
}

fun readEndpoint(): String = System.getenv("APP_API_URL") ?: "http://localhost"
""",
        encoding="utf-8",
    )
    code = code_model.Code()
    contract_kotlin.read(tmp_path, ["Profile.kt"], code)
    assert any(params == frozenset({"userId", "draft"}) for _, params in code.callables["ProfileFlow"])
    assert any(params == frozenset({"force"}) for _, params in code.callables["save"])
    where = next(w for w, _ in code.callables["ProfileFlow"])
    assert code.methods[where] == frozenset({"open", "save"})
    assert "APP_API_URL" in code.environment


def test_owners_tracks_public_functions_classes_properties_and_methods(tmp_path: Path) -> None:
    contract_kotlin = importlib.import_module("contract_kotlin")
    src = tmp_path / "Session.kt"
    src.write_text(
        """
package app.example

class Session(val token: String) {
    val expiresAt: Long = 0L
    private val internalSalt: String = ""
    fun refresh(force: Boolean): Boolean = force
    private fun clearCache() {}
}

fun startSession(userId: String) {}
private fun secretHelper(x: Int) {}
""",
        encoding="utf-8",
    )
    found = contract_kotlin.owners(tmp_path, ["Session.kt"])
    assert set(found) == {"Session", "Session.refresh", "startSession"}
    assert set(found["Session"].parameters) == {"token", "expiresAt"}
    assert set(found["Session.refresh"].parameters) == {"force"}
    assert set(found["startSession"].parameters) == {"userId"}


def test_kotlin_test_paths_are_excluded() -> None:
    is_test_file = importlib.import_module("design_guard").is_test_file
    assert is_test_file("app/composeApp/src/commonTest/kotlin/app/example/ProfileTest.kt")
    assert is_test_file("app/composeApp/src/desktopTest/kotlin/app/example/ScreenHelper.kt")
    assert is_test_file("app/composeApp/src/androidUnitTest/kotlin/app/example/FlowTests.kt")
    assert not is_test_file("app/composeApp/src/commonMain/kotlin/app/example/ProfileScreen.kt")
