import pytest

from magi.personal_tasks.service import PersonalTaskService, bind_personal_task_service
from magi.personal_tasks.store import PersonalTaskStore


@pytest.fixture
def personal_service(tmp_path, ensure_db_schema):
    path = tmp_path / "personal.db"
    ensure_db_schema("personal_tasks", path)
    service = PersonalTaskService(PersonalTaskStore(str(path)))
    bind_personal_task_service(service)
    yield service
    bind_personal_task_service(None)

@pytest.fixture
def private_tools():
    from magi.bootstrap.tool_capabilities import build_tool_capabilities
    from magi.core.tool_capabilities import ToolCapabilities
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

    use = UseContext.capture(owner_id="local_user", sender_ref="local_user", persona_id=None,
                             visibility_scope=OWNER_PRIVATE, purpose="chat")
    with bind_use(use):
        yield ToolCapabilities(private_caller=build_tool_capabilities().private_caller)
