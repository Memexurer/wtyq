from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class DbCreds:
    database: str
    user: str
    password: str
    host: str = "localhost"

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class CmsNotDiscoveredError(RuntimeError):
    pass
