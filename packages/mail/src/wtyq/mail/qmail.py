from wtyq.mysql import Mysql
from wtyq.host import RemoteContext

from wtyq.mail.mail import Mail, MailDomain


def dir_from_vpopmail_info(stdout: str) -> str:
    return stdout.splitlines()[-2].split(":", 1)[1].strip()


class Qmail:
    def __init__(self, host: RemoteContext):
        self.host = host

    async def mailbox(self, domain: str) -> MailDomain:
        sql = "SELECT pw_name, pw_passwd FROM vpopmail.vpopmail WHERE pw_domain = ?"
        rows = (await Mysql(self.host, "vpopmail").query(sql, domain)).dict()
        mails = [Mail(str(row["pw_name"]), str(row["pw_passwd"])) for row in rows]
        result = await self.host.run("/var/qmail/vpopmail/bin/vdominfo", domain, check=True)
        directory = dir_from_vpopmail_info(result.stdout.decode())
        return MailDomain(mails, domain, directory)

    async def update(self, domain: str, mails: list[Mail]) -> None:
        sql = "UPDATE vpopmail.vpopmail SET pw_passwd = ? WHERE pw_name = ? AND pw_domain = ?"
        mysql = Mysql(self.host, "vpopmail")
        for mail in mails:
            await mysql.update(sql, mail.hash, mail.name, domain)
