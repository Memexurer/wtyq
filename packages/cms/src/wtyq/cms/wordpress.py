from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

from wtyq.host import RemoteContext

from wtyq.cms.types import CmsNotDiscoveredError, DbCreds

WP_CONFIG = "wp-config.php"


def _mask_php_comments(content: str) -> str:
    masked = list(content)
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(content):
        char = content[index]
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            index += 1
            continue
        if char in "'\"":
            quote = char
            index += 1
            continue
        if content.startswith("//", index) or char == "#":
            end = content.find("\n", index)
            if end == -1:
                end = len(content)
            masked[index:end] = " " * (end - index)
            index = end
            continue
        if content.startswith("/*", index):
            end = content.find("*/", index + 2)
            end = len(content) if end == -1 else end + 2
            for position in range(index, end):
                if masked[position] not in "\r\n":
                    masked[position] = " "
            index = end
            continue
        index += 1
    return "".join(masked)


def _wp_define_match(content: str, key: str) -> re.Match[str] | None:
    searchable = _mask_php_comments(content)
    pattern = re.compile(
        rf"(define\s*\(\s*['\"]{key}['\"]\s*,\s*)(?P<quote>['\"])(?P<value>(?:\\.|(?!(?P=quote))[^\\])*)(?P=quote)\s*\)"
    )
    quote: str | None = None
    escaped = False
    for index, char in enumerate(searchable):
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in "'\"":
            quote = char
            continue
        if searchable.startswith("define", index):
            match = pattern.match(searchable, index)
            if match:
                return match
    return None


def parse_wp_defines(content: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in ("DB_NAME", "DB_USER", "DB_PASSWORD", "DB_HOST"):
        m = _wp_define_match(content, key)
        if m:
            quote = m.group("quote")
            out[key] = re.sub(rf"\\([\\{quote}])", r"\1", m.group("value"))
    if "DB_NAME" not in out:
        raise ValueError("wp-config.php: missing DB_NAME")
    return out


def update_wp_defines(content: str, creds: dict[str, str]) -> str:
    text = content
    for key in ("DB_NAME", "DB_USER", "DB_PASSWORD", "DB_HOST"):
        if key not in creds:
            continue
        val = creds[key].replace("\\", "\\\\").replace("'", "\\'")
        match = _wp_define_match(text, key)
        if match:
            text = text[: match.start("value")] + val + text[match.end("value") :]
    return text


def wp_config_path(site_dir: str) -> str:
    return f"{site_dir.rstrip('/')}/{WP_CONFIG}"


@dataclass
class WordPressCms:
    cms_id: ClassVar[str] = "wordpress"
    src_site_dir: str
    dest_site_dir: str | None = None
    _discovered: bool = False
    _source_db: DbCreds | None = None

    async def discover(self, host: RemoteContext) -> bool:
        if self._discovered:
            return True
        cfg = wp_config_path(self.src_site_dir)
        try:
            wp = parse_wp_defines(await host.files.file(cfg).read_text())
        except OSError:
            return False
        self._source_db = DbCreds(
            database=wp["DB_NAME"],
            user=wp["DB_USER"],
            password=wp["DB_PASSWORD"],
            host=wp.get("DB_HOST") or "localhost",
        )
        self._discovered = True
        return True

    def get_db_config(self) -> DbCreds:
        if not self._discovered or self._source_db is None:
            raise CmsNotDiscoveredError("wordpress not discovered")
        return self._source_db

    def dest_config_path(self) -> str:
        if not self._discovered:
            raise CmsNotDiscoveredError("wordpress not discovered")
        if not self.dest_site_dir:
            raise RuntimeError("dest_site_dir required")
        return wp_config_path(self.dest_site_dir)

    async def update_db_config(self, host: RemoteContext, dest_db: DbCreds) -> str:
        dest_cfg = self.dest_config_path()
        updated = update_wp_defines(
            await host.files.file(dest_cfg).read_text(),
            {
                "DB_NAME": dest_db.database,
                "DB_USER": dest_db.user,
                "DB_PASSWORD": dest_db.password,
                "DB_HOST": dest_db.host,
            },
        )
        await host.files.file(dest_cfg).write_text(updated)
        return dest_cfg
