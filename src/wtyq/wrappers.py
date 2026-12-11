from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

Argv = tuple[str, ...]
Wrapper = Callable[[Argv], Argv]


@dataclass(frozen=True, slots=True)
class Sudo:
    user: str | None = None

    def __call__(self, argv: Argv) -> Argv:
        user = ("-u", self.user) if self.user else ()
        return ("sudo", "-n", *user, "--", *argv)


@dataclass(frozen=True, slots=True)
class LxcAttach:
    name: str

    def __call__(self, argv: Argv) -> Argv:
        return ("lxc-attach", "-n", self.name, "--", *argv)


@dataclass(frozen=True, slots=True)
class Chdir:
    path: str

    def __call__(self, argv: Argv) -> Argv:
        return ("sh", "-c", 'cd -- "$1" && shift && exec "$@"', "sh", self.path, *argv)


@dataclass(frozen=True, slots=True)
class Source:
    path: str

    def __call__(self, argv: Argv) -> Argv:
        return ("sh", "-c", '. "$1" && shift && exec "$@"', "sh", self.path, *argv)


def wrap(argv: Argv, wrappers: tuple[Wrapper, ...]) -> Argv:
    for wrapper in reversed(wrappers):
        argv = tuple(wrapper(argv))
        if not argv:
            raise ValueError("wrapper returned empty argv")
    return argv
