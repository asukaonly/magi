"""Validate canonical workspace, session and code delegation locations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .storage_models.chat_asset_keys import asset_scope_identity_key, normalize_chat_asset_component
from .storage_models.chat_artifacts import CodeAgentArtifactPathError, normalize_code_agent_delegation_id

_STATIC_COMPONENT_PATTERN = re.compile(r"(?!\.{1,2}$)[A-Za-z0-9_.-]{1,128}")


def resolve_code_agent_workspace_root(value: str | Path) -> Path:
    """Return one existing canonical workspace without following aliases."""

    raw_path = Path(value).expanduser()
    if not raw_path.is_absolute():
        raise CodeAgentArtifactPathError("workspace root must be absolute")
    if ".." in raw_path.parts:
        raise CodeAgentArtifactPathError(
            "workspace root must not contain parent-directory aliases"
        )
    absolute_path = raw_path.absolute()
    if absolute_path.is_symlink():
        raise CodeAgentArtifactPathError(
            "workspace root must not be a symbolic link"
        )
    try:
        resolved_path = absolute_path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise CodeAgentArtifactPathError(
            "workspace root could not be resolved"
        ) from exc
    if resolved_path != absolute_path:
        raise CodeAgentArtifactPathError(
            "workspace root must not traverse symbolic links"
        )
    if not resolved_path.is_dir():
        raise CodeAgentArtifactPathError(
            "workspace root must be a directory"
        )
    return resolved_path


def _assert_unambiguous_artifact_child(parent: Path, component: str) -> None:
    expected_identity = asset_scope_identity_key(component)
    try:
        entries = parent.iterdir()
        for entry in entries:
            if (
                entry.name != component
                and asset_scope_identity_key(entry.name) == expected_identity
            ):
                raise CodeAgentArtifactPathError(
                    "code-agent path component identity is ambiguous"
                )
    except CodeAgentArtifactPathError:
        raise
    except OSError as exc:
        raise CodeAgentArtifactPathError(
            "code-agent parent directory could not be inspected"
        ) from exc


def _existing_real_artifact_directory(path: Path) -> Path | None:
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_dir():
        raise CodeAgentArtifactPathError(
            "code-agent scope is not a real directory"
        )
    try:
        resolved_path = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise CodeAgentArtifactPathError(
            "code-agent scope could not be resolved"
        ) from exc
    if resolved_path != path:
        raise CodeAgentArtifactPathError(
            "code-agent scope escaped its expected directory"
        )
    return path


def _resolve_artifact_child_directory(
    parent: Path,
    component: str,
    *,
    create: bool,
) -> Path | None:
    if not _STATIC_COMPONENT_PATTERN.fullmatch(component):
        raise CodeAgentArtifactPathError(
            "code-agent path component is invalid"
        )
    _assert_unambiguous_artifact_child(parent, component)
    child = parent / component
    existing = _existing_real_artifact_directory(child)
    if existing is not None or not create:
        return existing
    try:
        child.mkdir()
    except FileExistsError:
        pass
    except OSError as exc:
        raise CodeAgentArtifactPathError(
            "code-agent scope could not be created"
        ) from exc
    return _existing_real_artifact_directory(child)


def resolve_existing_workspace_session_dir(
    *,
    workspace_root: str | Path,
    session_id: object,
) -> tuple[Path, Path | None]:
    resolved_root = resolve_code_agent_workspace_root(workspace_root)
    normalized_session_id = normalize_chat_asset_component(
        session_id,
        label="session_id",
    )
    current = resolved_root
    for component in (".magi", "sessions", normalized_session_id):
        child = _resolve_artifact_child_directory(
            current,
            component,
            create=False,
        )
        if child is None:
            return resolved_root, None
        current = child
    return resolved_root, current


@dataclass(frozen=True, slots=True)
class CodeAgentArtifactLocator:
    """Validated filesystem locations for one exact code delegation."""

    workspace_root: Path
    session_id: str
    delegation_id: str

    def __init__(self, *, workspace_root: str | Path, session_id: object, delegation_id: object) -> None:
        object.__setattr__(self, "workspace_root", resolve_code_agent_workspace_root(workspace_root))
        object.__setattr__(self, "session_id", normalize_chat_asset_component(session_id, label="session_id"))
        object.__setattr__(self, "delegation_id", normalize_code_agent_delegation_id(delegation_id))

    @property
    def sessions_root(self) -> Path:
        return self.workspace_root / ".magi" / "sessions"

    @property
    def session_root(self) -> Path:
        return self.sessions_root / self.session_id

    @property
    def delegations_root(self) -> Path:
        return self.session_root / "delegations"

    @property
    def delegation_dir(self) -> Path:
        return self.delegations_root / self.delegation_id

    @property
    def worktrees_root(self) -> Path:
        return self.session_root / "worktrees"

    @property
    def worktree_dir(self) -> Path:
        return self.worktrees_root / self.delegation_id

    def ensure_delegation_dir(self) -> Path:
        """Create and validate the directory that owns delegation evidence."""

        delegation_dir = self._resolve_scope(
            (
                ".magi",
                "sessions",
                self.session_id,
                "delegations",
                self.delegation_id,
            ),
            create=True,
        )
        if delegation_dir is None:  # pragma: no cover - create=True guarantees a path
            raise CodeAgentArtifactPathError(
                "delegation directory was not created"
            )
        return delegation_dir

    def ensure_worktrees_root(self) -> Path:
        """Create and validate the parent directory for isolated worktrees."""

        worktrees_root = self._resolve_scope(
            (".magi", "sessions", self.session_id, "worktrees"),
            create=True,
        )
        if worktrees_root is None:  # pragma: no cover - create=True guarantees a path
            raise CodeAgentArtifactPathError(
                "worktrees directory was not created"
            )
        return worktrees_root

    def existing_delegation_dir(self) -> Path | None:
        """Return the exact delegation directory when it exists safely."""

        return self._resolve_scope(
            (
                ".magi",
                "sessions",
                self.session_id,
                "delegations",
                self.delegation_id,
            ),
            create=False,
        )

    def existing_worktree_dir(self) -> Path | None:
        """Return the exact worktree directory when it exists safely."""

        return self._resolve_scope(
            (
                ".magi",
                "sessions",
                self.session_id,
                "worktrees",
                self.delegation_id,
            ),
            create=False,
        )

    def validate_existing_scopes(self) -> None:
        """Read-only validation of any artifact scopes already on disk."""

        self.existing_delegation_dir()
        self.existing_worktree_dir()

    def ensure_delegation_child_dir(self, component: str) -> Path:
        """Create one static child directory below the delegation scope."""

        delegation_dir = self.ensure_delegation_dir()
        child = _resolve_artifact_child_directory(
            delegation_dir,
            component,
            create=True,
        )
        if child is None:  # pragma: no cover - create=True guarantees a path
            raise CodeAgentArtifactPathError(
                "code-agent child directory was not created"
            )
        return child

    def artifact_file(
        self,
        filename: str,
        *,
        require_delegation: bool,
    ) -> Path:
        """Return one non-symlink regular-file location in this delegation."""

        if not _STATIC_COMPONENT_PATTERN.fullmatch(filename):
            raise CodeAgentArtifactPathError(
                "code-agent artifact filename is invalid"
            )
        delegation_dir = (
            self.existing_delegation_dir()
            if require_delegation
            else self.ensure_delegation_dir()
        )
        if delegation_dir is None:
            raise CodeAgentArtifactPathError(
                "delegation directory does not exist"
            )
        _assert_unambiguous_artifact_child(delegation_dir, filename)
        path = delegation_dir / filename
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_file():
                raise CodeAgentArtifactPathError(
                    "code-agent artifact is not a real regular file"
                )
            try:
                resolved_path = path.resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise CodeAgentArtifactPathError(
                    "code-agent artifact could not be resolved"
                ) from exc
            if resolved_path != path:
                raise CodeAgentArtifactPathError(
                    "code-agent artifact escaped its expected directory"
                )
        return path

    def validate_worktree_path(self, worktree_path: str | Path) -> Path:
        """Reject a worktree argument that does not match this identity."""

        raw_path = Path(worktree_path).expanduser()
        if (
            not raw_path.is_absolute()
            or ".." in raw_path.parts
            or raw_path.absolute() != self.worktree_dir
        ):
            raise CodeAgentArtifactPathError(
                "worktree path does not match the delegation identity"
            )
        existing = self.existing_worktree_dir()
        return existing if existing is not None else self.worktree_dir

    def _resolve_scope(
        self,
        components: tuple[str, ...],
        *,
        create: bool,
    ) -> Path | None:
        current = self.workspace_root
        for component in components:
            child = _resolve_artifact_child_directory(
                current,
                component,
                create=create,
            )
            if child is None:
                return None
            current = child
        return current
