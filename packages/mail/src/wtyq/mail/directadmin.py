from __future__ import annotations

import json

from wtyq.host import RemoteContext

from wtyq.mail.mail import Mail, MailDomain


class DirectAdmin:
    script = """import json, os, stat, sys, tempfile
path, payload = sys.argv[1:]
hashes = json.loads(payload)
info = os.stat(path)
with open(path, encoding="utf-8") as source:
    lines = source.readlines()
fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path), text=True)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as target:
        for line in lines:
            fields = line.rstrip("\\n").split(":")
            if fields and fields[0] in hashes and len(fields) > 1:
                fields[1] = hashes[fields[0]]
                line = ":".join(fields) + "\\n"
            target.write(line)
    os.chmod(temporary, stat.S_IMODE(info.st_mode))
    os.chown(temporary, info.st_uid, info.st_gid)
    os.replace(temporary, path)
except BaseException:
    os.unlink(temporary)
    raise
"""

    def __init__(self, host: RemoteContext, directory: str):
        self.host = host
        self.directory = directory

    @staticmethod
    def passwd_path(domain: str) -> str:
        if not domain or "/" in domain or domain in {".", ".."}:
            raise ValueError("invalid mail domain")
        return f"/etc/virtual/{domain}/passwd"

    async def mailbox(self, domain: str) -> MailDomain:
        output = await self.host.files.file(self.passwd_path(domain)).read_text()
        mails = []
        for line in output.splitlines():
            fields = line.split(":", 2)
            if len(fields) > 1 and fields[0] and not fields[0].startswith("#"):
                mails.append(Mail(fields[0], fields[1]))
        return MailDomain(mails, domain, self.directory)

    async def update(self, domain: str, mails: list[Mail]) -> None:
        hashes = {mail.name: mail.hash for mail in mails}
        if not hashes:
            return
        await self.host.run("python3", "-c", self.script, self.passwd_path(domain), json.dumps(hashes), check=True)
