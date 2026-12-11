from __future__ import annotations

from wtyq.host import RemoteContext

from wtyq.cms.concrete import ConcreteCms
from wtyq.cms.joomla import JoomlaCms
from wtyq.cms.protocol import CmsDbHandler
from wtyq.cms.wordpress import WordPressCms

CMS_REGISTRY: list[type[CmsDbHandler]] = [WordPressCms, JoomlaCms, ConcreteCms]


async def discover_cms(host: RemoteContext, src_site_dir: str, dest_site_dir: str | None) -> CmsDbHandler | None:
    for cms_cls in CMS_REGISTRY:
        handler = cms_cls(src_site_dir, dest_site_dir=dest_site_dir)
        if await handler.discover(host):
            return handler
    return None
