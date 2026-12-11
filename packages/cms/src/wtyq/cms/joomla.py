from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

from wtyq.host import RemoteContext

from wtyq.cms.types import CmsNotDiscoveredError, DbCreds
from wtyq.cms.wordpress import _mask_php_comments

JOOMLA_CONFIG = "configuration.php"


def joomla_config_path(site_dir: str) -> str:
    return f"{site_dir.rstrip('/')}/{JOOMLA_CONFIG}"


def parse_joomla_config(content: str) -> dict[str, str]:
    searchable = _mask_php_comments(content)
    out: dict[str, str] = {}
    for key in ("user", "password", "db", "host"):
        match = re.search(
            rf"\$\s*{key}\s*=\s*(['\"])(.*?)\1\s*;",
            searchable,
            re.DOTALL,
        )
        if match:
            out[key] = match.group(2)
    return out


def update_joomla_config(content: str, creds: dict[str, str]) -> str:
    text = content
    for key, value in creds.items():
        if key not in {"user", "password", "db", "host"}:
            continue
        searchable = _mask_php_comments(text)
        match = re.search(
            rf"\$\s*{key}\s*=\s*(['\"])(.*?)\1\s*;",
            searchable,
            re.DOTALL,
        )
        if not match:
            continue
        quote = match.group(1)
        escaped = value.replace("\\", "\\\\").replace(quote, f"\\{quote}")
        replacement = f"${key} = {quote}{escaped}{quote};"
        text = text[: match.start()] + replacement + text[match.end() :]
    return text


@dataclass
class JoomlaCms:
    cms_id: ClassVar[str] = "joomla"
    src_site_dir: str
    dest_site_dir: str | None = None
    _discovered: bool = False
    _source_db: DbCreds | None = None

    async def discover(self, host: RemoteContext) -> bool:
        if self._discovered:
            return True
        cfg = joomla_config_path(self.src_site_dir)
        try:
            values = parse_joomla_config(await host.files.file(cfg).read_text())
        except OSError:
            return False
        self._source_db = DbCreds(
            database=values["db"],
            user=values["user"],
            password=values["password"],
            host=values.get("host") or "localhost",
        )
        self._discovered = True
        return True

    def get_db_config(self) -> DbCreds:
        if not self._discovered or self._source_db is None:
            raise CmsNotDiscoveredError("joomla not discovered")
        return self._source_db

    def dest_config_path(self) -> str:
        if not self._discovered:
            raise CmsNotDiscoveredError("joomla not discovered")
        if not self.dest_site_dir:
            raise RuntimeError("dest_site_dir required")
        return joomla_config_path(self.dest_site_dir)

    async def update_db_config(self, host: RemoteContext, dest_db: DbCreds) -> str:
        dest_cfg = self.dest_config_path()
        updated = update_joomla_config(
            await host.files.file(dest_cfg).read_text(),
            {
                "db": dest_db.database,
                "user": dest_db.user,
                "password": dest_db.password,
                "host": dest_db.host,
            },
        )
        await host.files.file(dest_cfg).write_text(updated)
        return dest_cfg
