"""Compose shared chat queries with local cleanup and trace dependencies."""


from magi_chat_storage.relational_reader import RelationalChatReadRepository as SharedChatReader

from ...utils.runtime import get_runtime_paths
from ..cleanup_plan import ChatAssetInventory
from ..workspace_preferences import RecentWorkspaceRepository
from .host import LocalChatStorageHost
from magi_chat_storage.relational import ChatReadDatabase


class RelationalChatReadRepository(SharedChatReader):
    def __init__(
        self, *, database: ChatReadDatabase, asset_inventory: ChatAssetInventory,
        workspace_preferences: RecentWorkspaceRepository,
    ) -> None:
        self.workspace_preferences = workspace_preferences
        self._asset_inventory = asset_inventory
        super().__init__(database=database, host=LocalChatStorageHost(
            get_runtime_paths(), assets=asset_inventory,
        ))

    def fork(self) -> "RelationalChatReadRepository":
        return RelationalChatReadRepository(
            database=self.database, asset_inventory=self._asset_inventory,
            workspace_preferences=self.workspace_preferences,
        )
