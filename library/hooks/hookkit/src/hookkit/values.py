"""Typed views of the JSON a harness sends a hook."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import cast

parse_json: Callable[[str], object] = json.loads


def as_object(value: object) -> dict[str, object] | None:
    return cast("dict[str, object]", value) if isinstance(value, dict) else None


def as_list(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []
