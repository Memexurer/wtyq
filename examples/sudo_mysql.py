import asyncio

from wtyq import SshHost, Sudo
from wtyq.mysql import Mysql


async def main() -> None:
    expected = """backslash=\\ double=\" single=' amp=& dollar=$ pipe=| semi=; backtick=` glob=*? brackets=[]{}() redirect=<> newline=\n tab=\t end"""

    async with SshHost("root@localhost") as ssh:
        async with ssh.context(Sudo()) as root:
            result = await Mysql(root).query("SELECT ? AS payload", expected)

    assert result.columns == ("payload",)
    assert result.rows == ((expected,),)
    print(result.rows[0][0])


if __name__ == "__main__":
    asyncio.run(main())
