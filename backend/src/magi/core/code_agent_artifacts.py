"""Remove code delegation artifacts only through the host cleanup lifecycle."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

from magi_plugin_sdk.code_agent_paths import CodeAgentArtifactLocator, resolve_existing_workspace_session_dir
from magi_plugin_sdk.storage_models.chat_artifacts import (
    CodeAgentArtifactPathError,
    CodeAgentDelegationReference,
    WorkspaceSessionArtifactReference,
)
from magi_plugin_sdk.subprocess import hidden_process_kwargs


class CodeAgentArtifactDeletionError(RuntimeError):
    """Raised when code-delegation evidence could not be removed completely."""


class CodeAgentArtifactGC:
    """Remove Magi-owned logs, diffs, and temporary worktrees."""

    def delete_references(
        self,
        references: list[CodeAgentDelegationReference],
    ) -> int:
        """Delete each exact delegation scope, leaving applied workspace edits."""

        deleted = 0
        seen: set[tuple[str, str, str]] = set()
        for reference in references:
            identity = (
                reference.workspace_path,
                reference.session_id,
                reference.delegation_id,
            )
            if identity in seen:
                continue
            seen.add(identity)
            if self._delete_reference(reference):
                deleted += 1
        return deleted

    def _delete_reference(self, reference: CodeAgentDelegationReference) -> bool:
        raw_workspace_root = Path(reference.workspace_path).expanduser()
        if not raw_workspace_root.is_absolute():
            raise CodeAgentArtifactDeletionError(
                "Code delegation workspace must be absolute"
            )
        if raw_workspace_root.is_symlink():
            raise CodeAgentArtifactDeletionError(
                "Code delegation workspace is not a real directory"
            )
        if not raw_workspace_root.exists():
            return False
        try:
            locator = CodeAgentArtifactLocator(
                workspace_root=raw_workspace_root,
                session_id=reference.session_id,
                delegation_id=reference.delegation_id,
            )
            worktree_path = locator.existing_worktree_dir()
            delegation_path = locator.existing_delegation_dir()
        except (CodeAgentArtifactPathError, ValueError) as exc:
            raise CodeAgentArtifactDeletionError(
                "Code delegation identity or path is not safe"
            ) from exc
        existed = worktree_path is not None or delegation_path is not None

        removed_git_artifact = self._remove_worktree_and_branch(
            workspace_root=locator.workspace_root,
            worktree_path=worktree_path,
            delegation_id=locator.delegation_id,
        )
        if delegation_path is not None:
            self._remove_tree(delegation_path)

        for directory in (
            locator.worktrees_root,
            locator.delegations_root,
            locator.session_root,
            locator.sessions_root,
        ):
            self._remove_empty_directory(directory)
        return existed or removed_git_artifact

    def _remove_worktree_and_branch(
        self,
        *,
        workspace_root: Path,
        worktree_path: Path | None,
        delegation_id: str,
    ) -> bool:
        removed = worktree_path is not None
        if worktree_path is not None:
            self._run_git(
                workspace_root,
                "worktree",
                "remove",
                "--force",
                str(worktree_path),
            )
            if worktree_path.exists():
                self._remove_tree(worktree_path)
            if worktree_path.exists() or worktree_path.is_symlink():
                raise CodeAgentArtifactDeletionError(
                    "Code delegation worktree could not be deleted"
                )
        prune_result = self._run_git(workspace_root, "worktree", "prune")
        if prune_result.returncode != 0:
            raise CodeAgentArtifactDeletionError(
                "Code delegation worktree metadata could not be deleted"
            )
        branch = f"refs/heads/magi/delegation/{delegation_id}"
        branch_state = self._run_git(
            workspace_root,
            "show-ref",
            "--verify",
            "--quiet",
            branch,
        )
        if branch_state.returncode == 0:
            removed = True
            self._run_git(
                workspace_root,
                "branch",
                "-D",
                f"magi/delegation/{delegation_id}",
            )
            branch_state = self._run_git(
                workspace_root,
                "show-ref",
                "--verify",
                "--quiet",
                branch,
            )
        if branch_state.returncode not in {1}:
            raise CodeAgentArtifactDeletionError(
                "Code delegation branch could not be deleted"
            )
        return removed

    @staticmethod
    def _run_git(
        workspace_root: Path,
        *arguments: str,
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["git", *arguments],
                cwd=workspace_root,
                capture_output=True,
                text=True,
                check=False,
                **hidden_process_kwargs(),
            )
        except OSError as exc:
            raise CodeAgentArtifactDeletionError(
                "Code delegation git metadata could not be inspected"
            ) from exc

    @staticmethod
    def _remove_tree(path: Path) -> None:
        def handle_remove_error(
            function: Any,
            failed_path: str,
            _error_info: Any,
        ) -> None:
            try:
                os.chmod(failed_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
                function(failed_path)
            except OSError:
                return

        try:
            shutil.rmtree(path, onerror=handle_remove_error)
        except OSError as exc:
            raise CodeAgentArtifactDeletionError(
                "Code delegation directory could not be deleted"
            ) from exc
        if path.exists() or path.is_symlink():
            raise CodeAgentArtifactDeletionError(
                "Code delegation directory could not be deleted"
            )

    @staticmethod
    def _remove_empty_directory(path: Path | None) -> None:
        if path is None or not path.exists():
            return
        try:
            path.rmdir()
        except OSError:
            return


class WorkspaceSessionArtifactGC:
    """Remove complete Magi session caches from exact user workspaces."""

    def delete_references(
        self,
        references: list[WorkspaceSessionArtifactReference],
    ) -> int:
        deleted = 0
        seen: set[tuple[str, str]] = set()
        for reference in references:
            identity = (reference.workspace_path, reference.session_id)
            if identity in seen:
                continue
            seen.add(identity)
            if self._delete_reference(reference):
                deleted += 1
        return deleted

    def _delete_reference(
        self,
        reference: WorkspaceSessionArtifactReference,
    ) -> bool:
        raw_workspace_root = Path(reference.workspace_path).expanduser()
        if not raw_workspace_root.is_absolute():
            raise CodeAgentArtifactDeletionError(
                "Workspace session cache root must be absolute"
            )
        if raw_workspace_root.is_symlink():
            raise CodeAgentArtifactDeletionError(
                "Workspace session cache root is not a real directory"
            )
        if not raw_workspace_root.exists():
            return False
        try:
            workspace_root, session_dir = resolve_existing_workspace_session_dir(
                workspace_root=raw_workspace_root,
                session_id=reference.session_id,
            )
        except (CodeAgentArtifactPathError, ValueError) as exc:
            raise CodeAgentArtifactDeletionError(
                "Workspace session cache identity or path is not safe"
            ) from exc
        if session_dir is None:
            return False

        CodeAgentArtifactGC._remove_tree(session_dir)
        CodeAgentArtifactGC._remove_empty_directory(workspace_root / ".magi" / "sessions")
        return True


__all__ = ["CodeAgentArtifactDeletionError", "CodeAgentArtifactGC", "WorkspaceSessionArtifactGC"]
