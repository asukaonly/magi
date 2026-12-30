from __future__ import annotations

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest

from magi.context import ContextAssemblyService, PromptContextAssembler, PromptContextRenderer
from magi.personality.loader import PersonalityConfig
from magi.personality.reflection_policy import PersonaChatState
from magi.personality.reflection_situation import ReflectionHints
from magi.utils.runtime import RuntimePaths


class _FakeMemory:
    persona_id = "test-active-id"
    personality_name = "default"

    async def get_core_personality(self):
        return PersonalityConfig()

    async def get_session_state(self, session_id: str):
        _ = session_id
        return None

    async def get_relationship(self, user_id: str):
        _ = user_id
        return {"sentiment_score": 0.2, "trust_level": 0.6}

    async def get_milestones(self, limit: int = 200, *, user_id: str | None = None):
        _ = limit
        return []

    async def list_relationship_norms(self, user_id: str, limit: int = 5):
        _ = (user_id, limit)
        return []


class TestContextAssemblyService(unittest.IsolatedAsyncioTestCase):
    async def test_build_prompt_package_can_disable_implicit_memory_retrieval(self):
        retrieval_memory_provider = AsyncMock(return_value=self._empty_retrieval_payload())
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
        )

        package = await service.build_prompt_package(
            user_id="u1",
            session_id="s1",
            user_message="Recheck the previous memory answer",
            task_category="recall_feedback_correction",
            tools=[],
            allow_implicit_memory=False,
        )

        retrieval_memory_provider.assert_not_awaited()
        self.assertEqual(package.memory_availability, "available")
        self.assertEqual(package.memory_retrieval_status, "bypassed")
        self.assertEqual(
            package.prompt_context.self_memory.retrieval_memory.l0_workbench,
            [],
        )

    async def test_restricted_turn_skips_profile_journal_state_and_even_supplied_implicit_payload(self):
        profile = SimpleNamespace(
            get_display_name=AsyncMock(return_value="test-profile-name"),
            get_preference_summary=AsyncMock(return_value={"favorite": "test-favorite"}),
            get_portrait_prompt_summary=AsyncMock(return_value=["test-profile-summary"]),
        )
        brief = SimpleNamespace(build_brief=AsyncMock(return_value=SimpleNamespace(
            entries=["test-life-brief"], recent_user_context_cue=None,
        )))
        journal = SimpleNamespace(chat_state=AsyncMock(return_value=PersonaChatState(entries=[{"text": "test-journal-entry"}])))
        memory = _FakeMemory()
        memory.get_session_state = AsyncMock(return_value=None)
        memory.get_relationship = AsyncMock(return_value={})
        memory.get_milestones = AsyncMock(return_value=[])
        memory.list_relationship_norms = AsyncMock(return_value=[])
        assembler = PromptContextAssembler(user_profile_service=profile, recent_life_brief_service=brief)
        assembler.persona_journal_service_factory = lambda: journal
        request = dict(
            agent_id="chat-agent", agent_type="chat", scenario="chat", task_category="general",
            user_id="owner", session_id="session", self_memory=memory, persona_name="default",
            user_message="Please do not search my records.",
            retrieved_memory_payload={"l0_workbench": [{"text": "test-workbench"}]},
        )
        restricted = await assembler.assemble(**request, allow_implicit_memory=False)
        for reader in (
            profile.get_display_name, profile.get_preference_summary, profile.get_portrait_prompt_summary,
            journal.chat_state, brief.build_brief, memory.get_session_state, memory.get_relationship,
            memory.get_milestones, memory.list_relationship_norms,
        ):
            reader.assert_not_awaited()
        self.assertEqual(restricted.profile_memory.prompt_summary, [])
        self.assertEqual(restricted.self_memory.retrieval_memory.l0_workbench, [])
        self.assertIsNotNone(restricted.self_memory.persona_turn_plan)
        request["user_message"] = "How have I been doing?"
        ordinary = await assembler.assemble(**request)
        self.assertEqual(ordinary.profile_memory.prompt_summary, ["test-profile-summary"])
        journal.chat_state.assert_awaited_once_with(user_id="owner", persona_id="test-active-id", session_id="session", query=request["user_message"], hints=ReflectionHints())
        self.assertEqual(ordinary.self_memory.persona_journal_entries, [{"text": "test-journal-entry"}])
        self.assertEqual(ordinary.self_memory.recent_life_brief, ["test-life-brief"])
        self.assertEqual(ordinary.self_memory.retrieval_memory.l0_workbench, [{"text": "test-workbench"}])

    async def test_build_prompt_package_exposes_unavailable_memory_without_failing_turn(self):
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=None,
        )

        package = await service.build_prompt_package(
            user_id="u1",
            session_id="s1",
            user_message="What did we discuss yesterday?",
            task_category="chat",
            tools=[],
        )

        self.assertEqual(package.memory_availability, "unavailable")
        self.assertEqual(package.memory_retrieval_status, "unavailable")
        self.assertEqual(
            package.prompt_context.self_memory.retrieval_memory.l0_workbench,
            [],
        )

    async def test_build_prompt_package_degrades_retrieval_failure_to_unavailable(self):
        retrieval_memory_provider = AsyncMock(side_effect=RuntimeError("storage offline"))
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
        )

        package = await service.build_prompt_package(
            user_id="u1",
            session_id="s1",
            user_message="What did we discuss yesterday?",
            task_category="chat",
            tools=[],
        )

        self.assertEqual(package.memory_availability, "unavailable")
        self.assertEqual(package.memory_retrieval_status, "failed")

    async def test_build_prompt_package_uses_user_message_for_retrieval_query(self):
        retrieval_memory_provider = AsyncMock(
            return_value={
                "l0_workbench": [
                    {
                        "session": {"session_id": "s1"},
                        "attention_items": [
                            {
                                "kind": "focus",
                                "summary": "The user is revisiting a refactor discussion.",
                                "status": "active",
                                "evidence_mode": "direct",
                            }
                        ],
                    }
                ],
                "l2_entity_cards": [{"entity_id": "user:u1"}],
                "l3_reflection_memory": [{"summary": "User wants to switch jobs"}],
                "l4_procedural_memory": [{"skill_name": "browser.open"}],
            }
        )
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
        )

        for user_message in ("帮我回忆昨天聊过的重构方案", "今天天气怎么样"):
            with self.subTest(user_message=user_message):
                retrieval_memory_provider.reset_mock()
                package = await service.build_prompt_package(
                    user_id="u1",
                    session_id="s1",
                    user_message=user_message,
                    task_category="chat",
                    tools=[],
                    recent_tool_errors=[
                        {
                            "tool_name": "memory_query",
                            "error_code": "TIMEOUT",
                            "error_message": "request timed out",
                        }
                    ],
                )

                retrieval_memory_provider.assert_awaited_once_with(
                    user_id="u1",
                    session_id="s1",
                    query=user_message,
                    task_category="chat",
                    context_text=user_message,
                    persona_id=None,
                    workspace_path=None,
                    allowed_layers=("L0",),
                    include_person_references=True,
                )
                self.assertIn("# Recent Tool Errors", package.working_context)
                self.assertEqual(
                    package.prompt_context.self_memory.retrieval_memory.l0_workbench[0][
                        "attention_items"
                    ][0]["kind"],
                    "focus",
                )

    async def test_same_nickname_preserves_each_persons_own_quote_in_working_context(self):
        references = [{
            "surface": "老林",
            "candidates": [
                {"entity_id": "person:zhou", "canonical_name": "林舟", "evidence": [
                    {"event_id": "event-a", "content": "他是我的同事。"}
                ]},
                {"entity_id": "person:chuan", "canonical_name": "林川", "evidence": [
                    {"event_id": "event-b", "content": "他是我的邻居。"}
                ]},
            ],
        }]
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            retrieval_memory_provider=AsyncMock(return_value={"person_references": references}),
            memory=_FakeMemory(),
        )
        package = await service.build_prompt_package(
            user_id="u1", session_id="fresh", user_message="今天又跟老林吵架了。", task_category="general",
        )
        candidates = [json.loads(line) for line in package.working_context.splitlines() if "user_quotes" in line]
        self.assertEqual(candidates, [
            {"name": "林舟", "user_quotes": ["他是我的同事。"]},
            {"name": "林川", "user_quotes": ["他是我的邻居。"]},
        ])
        self.assertIn("ask one brief question", package.working_context)
        self.assertNotIn("event-a", package.working_context)
        self.assertNotIn("林舟", package.system_prompt)

    async def test_build_prompt_package_allows_l4_only_for_procedural_opt_in(self):
        retrieval_memory_provider = AsyncMock(
            return_value={
                "l0_workbench": [
                    {
                        "session": {"session_id": "s1"},
                        "attention_items": [
                            {
                                "kind": "focus",
                                "summary": "The user is fixing the current bug.",
                                "status": "active",
                                "evidence_mode": "direct",
                            }
                        ],
                    }
                ],
                "l2_entity_cards": [],
                "l3_reflection_memory": [],
                "l4_procedural_memory": [{"skill_name": "repo_fix_flow"}],
            }
        )
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
        )

        package = await service.build_prompt_package(
            user_id="u1",
            session_id="s1",
            user_message="按之前那套流程修一下这个 bug",
            task_category="code_execution",
            scenario="code",
            tools=[],
        )

        retrieval_memory_provider.assert_awaited_once_with(
            user_id="u1",
            session_id="s1",
            query="按之前那套流程修一下这个 bug",
            task_category="code_execution",
            context_text="按之前那套流程修一下这个 bug",
            persona_id=None,
            workspace_path=None,
            allowed_layers=("L0", "L4"),
            include_person_references=False,
        )
        retrieval = package.prompt_context.self_memory.retrieval_memory
        self.assertEqual(retrieval.l4_procedural_memory[0]["skill_name"], "repo_fix_flow")

    async def test_build_prompt_package_uses_session_workspace_path_when_available(self):
        retrieval_memory_provider = AsyncMock(return_value=self._empty_retrieval_payload())
        session_workspace_provider = AsyncMock(return_value="/tmp/magi")
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
            session_workspace_provider=session_workspace_provider,
        )

        package = await service.build_prompt_package(
            user_id="u1",
            session_id="s1",
            user_message="看一下当前项目目录",
            task_category="chat",
            tools=[],
        )

        session_workspace_provider.assert_awaited_once_with(user_id="u1", session_id="s1")
        self.assertEqual(package.prompt_context.runtime_system.cwd, "/tmp/magi")
        self.assertIn("* Working Directory: /tmp/magi", package.runtime_world_state)

    async def test_switch_during_retrieval_keeps_original_persona_and_journal(self):
        from magi.context.contracts import ChatAssociationRequest
        from magi.personality.self_memory import SelfMemory

        memory = SelfMemory("first", persona_id="first", personality_config=PersonalityConfig(name="First"))
        journal = SimpleNamespace(chat_state=AsyncMock(return_value=PersonaChatState()))

        async def retrieve(**kwargs):
            self.assertEqual(kwargs["chat_association"].persona_id, "first")
            await memory.reload_personality(
                "second", personality_config=PersonalityConfig(name="Second"), persona_id="second",
                record_switch_milestone=False,
            )
            return {}

        service = ContextAssemblyService(
            agent_id="chat", agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(persona_journal_service_factory=lambda: journal),
            prompt_context_renderer=PromptContextRenderer(), memory=memory, retrieval_memory_provider=retrieve,
        )
        package = await service.build_prompt_package(
            user_id="owner", session_id="new", user_message="Hello", task_category="general", scenario="chat",
            persona_id="first", chat_association=ChatAssociationRequest(frozenset({"t"}), AsyncMock()),
        )
        self.assertEqual(memory.persona_id, "second")
        self.assertEqual(package.prompt_context.self_memory.persona_turn_plan.persona_name, "First")
        journal.chat_state.assert_awaited_once_with(
            user_id="owner", persona_id="first", session_id="new", query="Hello", hints=ReflectionHints(),
        )

    async def test_journal_continuity_does_not_extend_search_or_prompt(self):
        from magi.memory.l0.contracts import AttentionExchange

        recent = (AttentionExchange("t1", "private-reference", "previous-reply"),)
        journal = SimpleNamespace(chat_state=AsyncMock(return_value=PersonaChatState()))
        retrieve = AsyncMock(return_value={})
        service = ContextAssemblyService(
            agent_id="chat", agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(persona_journal_service_factory=lambda: journal),
            prompt_context_renderer=PromptContextRenderer(), memory=_FakeMemory(), retrieval_memory_provider=retrieve,
        )
        params = dict(user_id="u1", session_id="s1", task_category="general", user_message="It broke.",
                      recent_exchanges=recent)
        package = await service.build_prompt_package(**params)
        self.assertEqual(journal.chat_state.await_args.kwargs["hints"].exchanges, recent)
        self.assertEqual(journal.chat_state.await_args.kwargs["query"], "It broke.")
        self.assertEqual(retrieve.await_args.kwargs["query"], "It broke.")
        self.assertEqual(package.memory_retrieval_status, "empty")
        self.assertNotIn("private-reference", str(package.prompt_context))
        self.assertNotIn("previous-reply", package.working_context)
        await service.build_prompt_package(**params, scenario="code")
        self.assertEqual(journal.chat_state.await_args.kwargs["hints"], ReflectionHints())
        journal.chat_state.reset_mock()
        await service.build_prompt_package(**params, allow_implicit_memory=False)
        journal.chat_state.assert_not_awaited()

    async def test_missing_pinned_persona_never_uses_active_journal(self):
        assembler = PromptContextAssembler()
        journal = SimpleNamespace(chat_state=AsyncMock())
        assembler.persona_journal_service_factory = lambda: journal
        service = ContextAssemblyService(
            agent_id="chat", agent_type="chat", prompt_context_assembler=assembler,
            prompt_context_renderer=PromptContextRenderer(), memory=_FakeMemory(),
            retrieval_memory_provider=None, persona_lookup=lambda _: None,
        )
        package = await service.build_prompt_package(
            user_id="owner", task_category="general", scenario="chat", persona_id="deleted",
        )
        journal.chat_state.assert_not_awaited()
        self.assertNotIn("persona_id", package.prompt_context.metadata)

    async def test_build_prompt_package_uses_stored_persona_id_for_prompt_identity(self):
        persona_config = PersonalityConfig.from_dict(
            {
                "name": "Pinned Persona",
                "identity_core": {
                    "identity_statement": "Pinned identity should drive this queued turn.",
                },
                "registers": {
                    "chat": {
                        "description": "Pinned chat",
                        "behavior": "Answer as the pinned persona.",
                    },
                },
            }
        )
        persona_lookup = AsyncMock(
            return_value=SimpleNamespace(
                persona_id="persona-pinned",
                slug="pinned_persona",
                config=persona_config,
            )
        )
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=AsyncMock(return_value=self._empty_retrieval_payload()),
            persona_lookup=persona_lookup,
        )

        package = await service.build_prompt_package(
            user_id="u1",
            session_id="s1",
            user_message="queued turn",
            task_category="chat",
            tools=[],
            persona_id="persona-pinned",
        )

        persona_lookup.assert_awaited_once_with("persona-pinned")
        self.assertEqual(package.prompt_context.metadata["persona_id"], "persona-pinned")
        self.assertIn("Pinned Persona", package.system_prompt)
        self.assertIn("Pinned identity should drive this queued turn.", package.system_prompt)

    async def test_build_prompt_package_falls_back_to_managed_default_workspace(self):
        retrieval_memory_provider = AsyncMock(return_value=self._empty_retrieval_payload())
        temporary_workspace = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_workspace.cleanup)
        managed_workspace = Path(temporary_workspace.name).resolve()
        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
        )

        with patch(
            "magi.context.runtime_world_state.get_default_chat_workspace_path",
            return_value=str(managed_workspace),
        ):
            package = await service.build_prompt_package(
                user_id="u1",
                session_id="s1",
                user_message="看一下默认目录",
                task_category="chat",
                tools=[],
            )

        self.assertEqual(package.prompt_context.runtime_system.cwd, str(managed_workspace))
        self.assertIn(
            f"* Working Directory: {managed_workspace}",
            package.runtime_world_state,
        )

    async def test_build_prompt_package_renders_active_text_and_pdf_attachments(self):
        retrieval_memory_provider = AsyncMock(return_value=self._empty_retrieval_payload())
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        runtime_paths = RuntimePaths(Path(temp_dir.name) / "runtime")
        text_path = (
            runtime_paths.chat_derived_dir / "s1" / "turn-1" / "att-text.txt"
        )
        pdf_path = (
            runtime_paths.chat_derived_dir / "s1" / "turn-1" / "att-pdf.txt"
        )
        text_path.parent.mkdir(parents=True, exist_ok=True)
        text_path.write_text("Alpha\nBeta\n", encoding="utf-8")
        pdf_path.write_text("Quarterly summary", encoding="utf-8")

        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
        )

        with patch(
            "magi.core.chat_assets.paths.get_runtime_paths",
            return_value=runtime_paths,
        ):
            package = await service.build_prompt_package(
                user_id="u1",
                session_id="s1",
                user_message="帮我总结附件",
                task_category="chat",
                tools=[],
                attachments=[
                    {
                        "attachment_id": "att-text",
                        "session_id": "s1",
                        "turn_id": "turn-1",
                        "kind": "text_file",
                        "original_name": "notes.md",
                        "parse_status": "parsed",
                        "derived_text_path": str(text_path),
                        "character_count": 11,
                        "truncated": False,
                    },
                    {
                        "attachment_id": "att-pdf",
                        "session_id": "s1",
                        "turn_id": "turn-1",
                        "kind": "pdf",
                        "original_name": "report.pdf",
                        "parse_status": "parsed",
                        "derived_text_path": str(pdf_path),
                        "character_count": 17,
                        "truncated": False,
                        "page_count": 2,
                    },
                ],
            )

        self.assertIn("# Active Attachments", package.working_context)
        self.assertIn("notes.md", package.working_context)
        self.assertIn("Alpha\nBeta", package.working_context)
        self.assertIn("report.pdf", package.working_context)
        self.assertIn("Quarterly summary", package.working_context)

    async def test_build_prompt_package_prefers_full_attachment_text_over_excerpt(self):
        retrieval_memory_provider = AsyncMock(return_value=self._empty_retrieval_payload())
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        runtime_paths = RuntimePaths(Path(temp_dir.name) / "runtime")
        text_path = (
            runtime_paths.chat_derived_dir / "s1" / "turn-1" / "att-text.txt"
        )
        text_path.parent.mkdir(parents=True, exist_ok=True)
        text_path.write_text("First line\nSecond line\nFinal line", encoding="utf-8")

        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
        )

        with patch(
            "magi.core.chat_assets.paths.get_runtime_paths",
            return_value=runtime_paths,
        ):
            package = await service.build_prompt_package(
                user_id="u1",
                session_id="s1",
                user_message="完整看看附件",
                task_category="chat",
                tools=[],
                attachments=[
                    {
                        "attachment_id": "att-text",
                        "session_id": "s1",
                        "turn_id": "turn-1",
                        "kind": "text_file",
                        "original_name": "notes.md",
                        "parse_status": "parsed",
                        "derived_text_excerpt": "First line",
                        "derived_text_path": str(text_path),
                        "character_count": len("First line\nSecond line\nFinal line"),
                        "truncated": False,
                    },
                ],
            )

        self.assertIn("First line\nSecond line\nFinal line", package.working_context)
        self.assertNotIn("```text\nFirst line\n```", package.working_context)

    async def test_build_prompt_package_does_not_read_derived_text_outside_chat_storage(
        self,
    ):
        retrieval_memory_provider = AsyncMock(return_value=self._empty_retrieval_payload())
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        runtime_paths = RuntimePaths(Path(temp_dir.name) / "runtime")
        outside = runtime_paths.base_dir / "private.txt"
        outside.write_text("PRIVATE OUTSIDE TEXT", encoding="utf-8")
        owned = runtime_paths.chat_derived_dir / "s1" / "turn-1" / "att-owned.txt"
        owned.parent.mkdir(parents=True, exist_ok=True)
        owned.write_text("OWNED ATTACHMENT TEXT", encoding="utf-8")
        import builtins
        import io
        import os

        opened = []

        def observe_open(original):
            def checked_open(file, *args, **kwargs):
                if isinstance(file, (str, bytes, os.PathLike)):
                    path = Path(os.fsdecode(file)).resolve()
                    if path in (outside.resolve(), owned.resolve()):
                        opened.append(path)
                        assert path != outside.resolve(), "Unowned attachment opened"
                return original(file, *args, **kwargs)

            return checked_open

        service = ContextAssemblyService(
            agent_id="chat-agent",
            agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            memory=_FakeMemory(),
            retrieval_memory_provider=retrieval_memory_provider,
        )

        with patch("os.open", observe_open(os.open)), patch("io.open", observe_open(io.open)), patch(
            "builtins.open", observe_open(builtins.open)
        ), patch(
            "magi.core.chat_assets.paths.get_runtime_paths",
            return_value=runtime_paths,
        ):
            package = await service.build_prompt_package(
                user_id="u1",
                session_id="s1",
                user_message="看看附件",
                task_category="chat",
                tools=[],
                attachments=[
                    {
                        "attachment_id": "att-owned",
                        "session_id": "s1",
                        "turn_id": "turn-1",
                        "kind": "text_file",
                        "original_name": "owned.md",
                        "parse_status": "parsed",
                        "derived_text_path": str(owned),
                    },
                    {
                        "attachment_id": "att-text",
                        "session_id": "s1",
                        "turn_id": "turn-1",
                        "kind": "text_file",
                        "original_name": "notes.md",
                        "parse_status": "parsed",
                        "derived_text_path": str(outside),
                    },
                ],
            )

        self.assertNotIn("PRIVATE OUTSIDE TEXT", package.working_context)

        self.assertIn("OWNED ATTACHMENT TEXT", package.working_context)
        self.assertIn(owned.resolve(), opened)
        self.assertNotIn(outside.resolve(), opened)

    @staticmethod
    def _empty_retrieval_payload() -> dict[str, object]:
        return {
            "l0_workbench": [],
            "l2_entity_cards": [],
            "l3_reflection_memory": [],
            "l4_procedural_memory": [],
        }


async def test_dispatch_rechecks_both_exchange_and_relationship_state():
    from magi.memory.chat_association import ChatAssociation

    exchange_check = AsyncMock()
    state_check = AsyncMock(side_effect=RuntimeError("expired"))
    journal = SimpleNamespace(chat_state=AsyncMock(return_value=PersonaChatState(
        norms=[{"category": "boundary", "content": "Please do not tease me."}], before_dispatch=state_check,
    )))
    assembler = PromptContextAssembler(persona_journal_service_factory=lambda: journal)
    context = await assembler.assemble(
        agent_id="chat-agent", agent_type="chat", scenario="chat", task_category="general",
        user_id="owner", session_id="session", self_memory=_FakeMemory(), persona_name="default",
        user_message="I had a difficult day.",
        retrieved_memory_payload={"chat_association": ChatAssociation(("a quote",), exchange_check)},
    )
    with pytest.raises(RuntimeError, match="expired"):
        await context.self_memory.before_dispatch()
    exchange_check.assert_awaited_once()
    state_check.assert_awaited_once()


@pytest.mark.asyncio
async def test_host_audience_cannot_be_overridden_by_prompt_arguments_or_warm_brief(monkeypatch):
    from magi.config import get_config
    from magi.context.recent_life_brief import RecentLifeBrief, RecentLifeBriefService
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

    config = get_config().model_copy(deep=True)
    config.agent.memory.external_memory_use = "chat_association"
    monkeypatch.setattr("magi.memory.use_context.get_config", lambda: config)
    monkeypatch.setattr("magi.context.recent_life_brief.activity_revision", AsyncMock(return_value=(1,)))
    brief = RecentLifeBriefService(SimpleNamespace(l1=SimpleNamespace()))
    brief._compute_brief = AsyncMock(return_value=RecentLifeBrief(entries=("unpublished background",)))
    retrieval = AsyncMock(return_value={})
    service = ContextAssemblyService(
        agent_id="chat-agent", agent_type="chat", retrieval_memory_provider=retrieval,
        prompt_context_assembler=PromptContextAssembler(recent_life_brief_service=brief),
        prompt_context_renderer=PromptContextRenderer(), memory=_FakeMemory(),
    )

    def use(scope=OWNER_PRIVATE, **kwargs):
        return UseContext.capture(owner_id="u1", sender_ref="u1", persona_id="test-active-id",
                                  visibility_scope=scope, purpose="chat", **kwargs)

    async def build():
        return await service.build_prompt_package(user_id="u1", session_id="s1", user_message="hello",
                                                  task_category="general", tools=[], allow_implicit_memory=True)

    with bind_use(use()):
        old = await build()
        assert old.prompt_context.self_memory.recent_life_brief == ["unpublished background"]
        assert (await brief.build_brief(user_id="u1")).entries
        assert not (await brief.build_brief(user_id="another")).entries
    with bind_use(use("thread:meal")):
        package = await build()
        assert package.memory_retrieval_status == "bypassed"
        assert not package.prompt_context.self_memory.recent_life_brief
        assert not (await brief.build_brief(user_id="u1")).entries
    retrieval.assert_awaited_once()
    brief._compute_brief.assert_awaited_once()
    with bind_use(use(audience="dm")):
        assert (await brief.build_brief(user_id="u1")).entries
    assert brief._compute_brief.await_count == 2
    config.agent.memory.owner_channel_refs.append("1" * 64)
    with pytest.raises(RuntimeError, match="authorization"):
        await old.prompt_context.self_memory.before_dispatch()
    with bind_use(use()):
        assert (await brief.build_brief(user_id="u1")).entries
    assert brief._compute_brief.await_count == 3
