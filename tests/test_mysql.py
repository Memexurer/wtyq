import asyncio
import subprocess

import pytest

from wtyq.mysql import Mysql, QueryResult


class Remote:
    def __init__(self, output: bytes) -> None:
        self.output = output
        self.argv: tuple[str, ...] = ()

    def command(self, *argv: str):
        remote = self

        class Bound:
            def __init__(self, prefix: tuple[str, ...]) -> None:
                self.prefix = prefix

            def __getitem__(self, args: object):
                values = args if isinstance(args, tuple) else (args,)
                return Bound((*self.prefix, *(str(value) for value in values)))

            def __or__(self, other):
                return Bound((*self.prefix, "|", *other.prefix))

            def __gt__(self, target: str):
                return Bound((*self.prefix, ">", target))

            def __lt__(self, target: str):
                return Bound((*self.prefix, "<", target))

            async def run(self, **_: object) -> subprocess.CompletedProcess[bytes]:
                remote.argv = self.prefix
                return subprocess.CompletedProcess(self.prefix, 0, remote.output, b"")

        return Bound(argv)

    @property
    def cmd(self):
        return self
    def __getitem__(self, executable: str):
        return self.command(executable)


def test_prepared_query_keeps_values_out_of_sql_syntax() -> None:
    async def run() -> None:
        remote = Remote(b'''<?xml version="1.0"?><resultset xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><row><field name="payload">'"\\ $ &amp;\n</field><field name="missing" xsi:nil="true" /></row></resultset>''')
        value = "'\"\\ $ &\n"
        result = await Mysql(remote).query("SELECT ? AS payload, NULL AS missing", value)  # type: ignore[arg-type]

        assert result == QueryResult(("payload", "missing"), ((value, None),))
        assert remote.argv[:3] == ("mysql", "--xml", "--execute")
        script = remote.argv[3]
        assert value not in script
        assert "EXECUTE wtyq_stmt USING @wtyq_p0" in script

    asyncio.run(run())

def test_query_result_maps_rows_to_columns() -> None:
    result = QueryResult(("id", "name"), (("1", "one"), ("2", None)))

    assert result.dict() == [
        {"id": "1", "name": "one"},
        {"id": "2", "name": None},
    ]


def test_update_returns_affected_rows() -> None:
    async def run() -> None:
        remote = Remote(b'''<resultset><row><field name="__wtyq_affected_rows__">3</field></row></resultset>''')
        assert await Mysql(remote, "app").update("UPDATE items SET name=?", b"raw") == 3  # type: ignore[arg-type]
        assert remote.argv[:3] == ("mysql", "--xml", "--execute")
        assert remote.argv[4] == "app"
        assert "SELECT ROW_COUNT() AS __wtyq_affected_rows__" in remote.argv[3]

    asyncio.run(run())


def test_rejects_non_finite_parameters() -> None:
    async def run() -> None:
        with pytest.raises(TypeError, match="float"):
            await Mysql(Remote(b"")).query("SELECT ?", float("nan"))  # type: ignore[arg-type]

    asyncio.run(run())

def test_dump_sql_builds_mysqldump_command() -> None:
    async def run() -> None:
        remote = Remote(b"")
        mysql = Mysql(remote, "db", host="db.example", user="alice", password="secret")
        await mysql.dump_sql("/tmp/db.sql")
        assert remote.argv == (
            "mysqldump", "--password=secret",
            "--host", "db.example", "--user", "alice",
            "--single-transaction", "--quick", "db", ">", "/tmp/db.sql",
        )

    asyncio.run(run())


def test_query_passes_password_as_mysql_option() -> None:
    async def run() -> None:
        remote = Remote(b"<resultset />")
        await Mysql(remote, "db", user="alice", password="#special=+?").query("SELECT 1")
        assert remote.argv[0:4] == ("mysql", "--password=#special=+?", "--user", "alice")

    asyncio.run(run())


def test_import_sql_uses_gzip_pipeline() -> None:
    async def run() -> None:
        remote = Remote(b"")
        await Mysql(remote, "db").import_sql("/tmp/db.sql.gz")
        assert remote.argv == ("gzip", "-dc", "/tmp/db.sql.gz", "|", "mysql", "db")

    asyncio.run(run())


def test_import_sql_uses_input_redirection() -> None:
    async def run() -> None:
        remote = Remote(b"")
        await Mysql(remote, "db").import_sql("/tmp/db.sql")
        assert remote.argv == ("mysql", "db", "<", "/tmp/db.sql")

    asyncio.run(run())
