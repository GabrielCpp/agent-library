"""What the guard reads out of a system's code, whatever language holds it.

Each language has a reader. A reader fills one `Code` for the contract items and one table of `Owner`
for the additions. `contract_code.py` picks the reader by a file's suffix.

- `callables`: a name, and the parameters of each definition of it. A function and a method are read by
  their parameters. A type is read by what builds it: its constructor when the code defines one, or its
  public fields.
- `names`: every identifier the code writes.
- `literals`: every string the code writes, and each command the code or its manifest names.
- `flags` and `environment`: each flag the code hands to an argument parser and each environment
  variable it reads by name, with the place that does it.
- `methods`: the public methods of each type, keyed by the place that defines the type.
- `inherited`: the fields a type takes from its parent and not from its caller.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass
class Code:
    callables: dict[str, list[tuple[str, frozenset[str]]]] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)
    literals: set[str] = field(default_factory=set)
    flags: dict[str, str] = field(default_factory=dict)
    environment: dict[str, str] = field(default_factory=dict)
    inherited: dict[str, frozenset[str]] = field(default_factory=dict)
    methods: dict[str, frozenset[str]] = field(default_factory=dict)


@dataclass
class Owner:
    kind: Literal["class", "function", "method"]
    where: str
    parameters: dict[str, int]
