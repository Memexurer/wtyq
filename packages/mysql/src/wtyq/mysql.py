from __future__ import annotations

import math
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeAlias

from wtyq.host import RemoteContext

if TYPE_CHECKING:
    from wtyq.commands import Command

MysqlValue: TypeAlias = str | bytes | int | float | bool | None


@dataclass(frozen=True, slots=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[str | None, ...], ...]

    def dict(self) -> list[dict[str, str | None]]:
        return [dict(zip(self.columns, row, strict=True)) for row in self.rows]


class Mysql:
    def __init__(
        self,
        remote: RemoteContext,
        database: str | None = None,
        *,
        host: str | None = None,
        user: str | None = None,
        password: str | None = None,
    ) -> None:
        self._remote = remote
        self._database = database
        self._host = host
        self._user = user
        self._password = password

    async def query(
        self,
        sql: str,
        *parameters: MysqlValue,
        timeout: float | None = None,
    ) -> QueryResult:
        result = await self._run(sql, parameters, timeout=timeout)
        return _parse_result(result.stdout)

    async def update(
        self,
        sql: str,
        *parameters: MysqlValue,
        timeout: float | None = None,
    ) -> int:
        result = await self._run(sql, parameters, timeout=timeout, row_count=True)
        parsed = _parse_result(result.stdout)
        if parsed.columns != ("__wtyq_affected_rows__",) or len(parsed.rows) != 1:
            raise ValueError("mysql did not return an affected-row count")
        value = parsed.rows[0][0]
        if value is None:
            raise ValueError("mysql returned a null affected-row count")
        return int(value)

    async def _run(
        self,
        sql: str,
        parameters: tuple[MysqlValue, ...],
        *,
        timeout: float | None,
        row_count: bool = False,
    ) -> subprocess.CompletedProcess[bytes]:
        script = _prepare(sql, parameters)
        if row_count:
            script += "SELECT ROW_COUNT() AS __wtyq_affected_rows__;"
        script += "DEALLOCATE PREPARE wtyq_stmt;"
        return await self._client("mysql", "--xml", "--execute", script).run(timeout=timeout, check=True)

    async def dump_sql(
        self,
        destination: str,
        *,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        """Dump the configured database to a remote file."""
        return await (self._client("mysqldump", "--single-transaction", "--quick") > destination).run(
            timeout=timeout, check=True
        )

    async def import_sql(
        self,
        source: str,
        *,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        """Import a remote SQL file into the configured database."""
        command = self._client("mysql")
        if source.endswith((".gz", ".gzip")):
            command = self._remote["gzip"]["-dc", source] | command
        else:
            command = command < source
        return await command.run(timeout=timeout, check=True)

    def _client(self, executable: str, *options: str) -> Command:
        argv = [executable]
        if self._host is not None:
            argv.extend(("--host", self._host))
        if self._user is not None:
            argv.extend(("--user", self._user))
        argv.extend(options)
        if self._database is not None:
            argv.append(self._database)
        if self._password is not None:
            argv.insert(1, f"--password={self._password}")
        return self._remote.command(*argv)


def _prepare(sql: str, parameters: tuple[MysqlValue, ...]) -> str:
    statements = [
        f"SET @wtyq_sql=CONVERT(X'{sql.encode().hex()}' USING utf8mb4)",
        *(f"SET @wtyq_p{i}={_literal(value)}" for i, value in enumerate(parameters)),
        "PREPARE wtyq_stmt FROM @wtyq_sql",
        "EXECUTE wtyq_stmt" + (
            " USING " + ",".join(f"@wtyq_p{i}" for i in range(len(parameters)))
            if parameters
            else ""
        ),
    ]
    return ";".join(statements) + ";"


def _literal(value: MysqlValue) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return f"CONVERT(X'{value.encode().hex()}' USING utf8mb4)"
    if isinstance(value, bytes):
        return f"X'{value.hex()}'"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return repr(value)
    raise TypeError(f"unsupported mysql parameter: {type(value).__name__}")


def _parse_result(output: bytes) -> QueryResult:
    try:
        root = ET.fromstring(output)
    except ET.ParseError as error:
        raise ValueError("mysql returned invalid XML") from error
    rows = root.findall("row")
    columns = tuple(field.attrib["name"] for field in rows[0]) if rows else ()
    values = tuple(
        tuple(None if field.attrib.get("{http://www.w3.org/2001/XMLSchema-instance}nil") == "true" else field.text or "" for field in row)
        for row in rows
    )
    if any(tuple(field.attrib["name"] for field in row) != columns for row in rows):
        raise ValueError("mysql returned inconsistent columns")
    return QueryResult(columns, values)
