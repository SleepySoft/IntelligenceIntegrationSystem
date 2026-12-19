"""EntityAlias V2：基于 SQLite 的类型化实体别名候选服务。

V2 事实库独立于 V1 JSONL，通过 iis_integration 装配生产解析与影子观察。
"""

from .model import (
    AliasV2Error,
    EntityName,
    EntityRecord,
    ResolutionCandidate,
    ResolutionResult,
)
from .service import EntityAliasV2Service
from .production import (
    EntityAliasV2ProductionAdapter,
    EntityRegistryRouter,
    ProductionPolicy,
)
from .store import SQLiteAliasV2Store
from .types import CANONICAL_TYPES, normalize_entity_type

__all__ = [
    "AliasV2Error",
    "CANONICAL_TYPES",
    "EntityAliasV2Service",
    "EntityAliasV2ProductionAdapter",
    "EntityRegistryRouter",
    "EntityName",
    "EntityRecord",
    "ResolutionCandidate",
    "ResolutionResult",
    "ProductionPolicy",
    "SQLiteAliasV2Store",
    "normalize_entity_type",
]
