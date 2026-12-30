"""Channel fixtures backed by the migrated identity store."""

from magi.identity import IdentityBindingsStore, LocalUserResolver
from magi.utils.runtime import RuntimePaths

from _shared.db_schema import apply_chain_schema


def local_channel_resolver(paths: RuntimePaths) -> LocalUserResolver:
    apply_chain_schema("identity", paths.identity_db_path)
    return LocalUserResolver(bindings_store=IdentityBindingsStore(db_path=str(paths.identity_db_path)))
