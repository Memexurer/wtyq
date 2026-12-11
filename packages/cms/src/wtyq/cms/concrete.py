from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

from wtyq.host import RemoteContext

from wtyq.cms.types import CmsNotDiscoveredError, DbCreds
from wtyq.cms.wordpress import _mask_php_comments

DATABASE_CONFIG = "application/config/database.php"


def parse_concrete_database(content: str) -> DbCreds:
    """Parse the concrete connection credentials from ConcreteCMS database.php."""
    searchable = _mask_php_comments(content)
    connection = re.search(
        r"['\"]concrete['\"]\s*=>\s*\[(?P<body>.*?)\]\s*,?\s*\]",
        searchable,
        re.DOTALL,
    )
    if not connection:
        raise ValueError("ConcreteCMS database.php: concrete connection missing")
    body = connection.group("body")

    def value(key: str, required: bool = True) -> str:
        match = re.search(rf"['\"]{re.escape(key)}['\"]\s*=>\s*['\"]([^'\"]*)['\"]", body)
        if not match:
            if required:
                raise ValueError(f"ConcreteCMS database.php: missing {key}")
            return ""
        return match.group(1)

    return DbCreds(
        database=value("database"),
        user=value("username"),
        password=value("password"),
        host=value("server", required=False) or "localhost",
    )


@dataclass
class ConcreteCms:
    cms_id: ClassVar[str] = "concrete"
    src_site_dir: str
    dest_site_dir: str | None = None
    _discovered: bool = False
    _source_db: DbCreds | None = None

    async def discover(self, host: RemoteContext) -> bool:
        if self._discovered:
            return True
        config = f"{self.src_site_dir.rstrip('/')}/{DATABASE_CONFIG}"
        try:
            content = await host.files.file(config).read_text()
        except OSError:
            return False
        self._source_db = parse_concrete_database(content)
        self._discovered = True
        return True

    def get_db_config(self) -> DbCreds:
        if not self._discovered or self._source_db is None:
            raise CmsNotDiscoveredError("concrete not discovered")
        return self._source_db

    async def update_db_config(self, host: RemoteContext, dest_db: DbCreds) -> str:
        raise NotImplementedError("ConcreteCMS database config updates are not implemented")
