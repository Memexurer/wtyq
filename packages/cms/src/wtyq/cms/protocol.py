from __future__ import annotations

from typing import ClassVar, Protocol, runtime_checkable

from wtyq.host import RemoteContext

from wtyq.cms.types import DbCreds


@runtime_checkable
class CmsDbHandler(Protocol):
    cms_id: ClassVar[str]

    def __init__(self, src_site_dir: str, dest_site_dir: str | None = None) -> None: ...

    async def discover(self, host: RemoteContext) -> bool: ...

    def get_db_config(self) -> DbCreds: ...
    async def update_db_config(self, host: RemoteContext, dest_db: DbCreds) -> str: ...
