from base64 import b64decode

import phpserialize
from wtyq import SshConfig, SshHost, Sudo
from wtyq.mysql import Mysql


async def reset_2fa(mailbox: str) -> bool:
    config = SshConfig(
        "ops@webmail.example.com", port=2222,
        ssh_args=("-J", "bastion"), agent_sudo=False,
    )
    async with SshHost(config) as ssh, ssh.context(Sudo()) as root:
        db = Mysql(root, database="webmail_roundcube")
        rows = (await db.query(
            "SELECT user_id, preferences FROM users WHERE username = ? LIMIT 2",
            mailbox,
        )).rows
        if len(rows) != 1 or rows[0][1] is None:
            raise RuntimeError("Expected one mailbox with non-NULL preferences")

        user_id, preferences = rows[0]
        prefs = phpserialize.loads(preferences)
        if not isinstance(prefs, dict):
            raise ValueError("Expected a PHP preferences array")
        if b"x2fa" not in prefs:
            return False
        del prefs[b"x2fa"]

        if await db.update(
            "UPDATE users SET preferences = ? WHERE user_id = ?",
            phpserialize.dumps(prefs), user_id, 
        ) != 1:
            raise RuntimeError("Preferences changed during reset")
        return True