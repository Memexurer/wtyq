from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass
class Mail:
    name: str
    hash: str


@dataclass
class MailDomain:
    mails: list[Mail]
    domain: str
    directory: str


@runtime_checkable
class MailServer(Protocol):
    async def mailbox(self, domain: str) -> MailDomain: ...

    async def update(self, domain: str, mails: list[Mail]) -> None: ...
