import asyncio

from wtyq import SshHost


async def main() -> None:
    async with SshHost("root@localhost") as ssh:
        result = await ssh.run("uname", "-a", check=True)
        print(result.stdout.decode().strip())


if __name__ == "__main__":
    asyncio.run(main())
