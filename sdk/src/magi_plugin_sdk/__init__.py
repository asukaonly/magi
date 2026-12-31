"""Magi Plugin SDK — public API.

Install this package to develop Magi plugins without pulling in the full
Magi backend runtime:

    pip install magi-plugin-sdk

Then in your plugin:

    from magi_plugin_sdk import Plugin, SourceSpec, ExtensionFieldSpec

External plugins import only this package. Host implementation modules are
not part of the plugin authoring contract.
"""

from .endpoints import EndpointRef, IngressContext
from .storage import (
    StorageProvider, StorageProviderSpec, StorageOpen, StorageOpened,
    StorageCall, StorageResult,
)

from .base import Plugin
from .audio import (
    AudioClip, AudioOutputChannel, AudioOutputTarget, AudioTargetInfo, AudioPlaybackReceipt,
    AudioPlaybackState,
)
from .context import PluginContext, PluginCredentials
from .hooks import HookContext, HookDecision, HookEventType, HookOutcome, HookHandler
from .providers import (
    WebSearchHit, WebSearchRequest, WebSearchResult, WebSearchProvider,
    ProviderUsage, ProviderToolCall, ModelRequest, ModelResult, ModelEvent,
    ExternalAgentRequest, ExternalAgentResult, ExternalAgentEvent,
    ModelProvider, ExternalAgentProvider, ExternalAgentStream,
)
from .runtime import (
    SDK_VERSION, PLUGIN_PROTOCOL_VERSION, PluginConnection, ConnectionStatus,
    CapabilityGrant, InvocationIdentity, ResourceRef, SourceChange,
    SourceChangeBatch, CapabilityReadiness, OperationSpec, OperationResult,
    PluginHandshake,
)
from .source_query import (
    SourceScope, QueryableSource, SourceQueryCapabilities, SourceQueryRequest, SourceQueryResult, SourceEvidence,
)
from .runtime import SourceCoverage, SourceCoverageScope
from .control import ControlRequest
from .delivery import DeliveryContent, DeliveryReceipt
from .channels import (
    Channel,
    ChannelConfig,
    ChannelCursorClearProof,
    ChannelInboundClearStrategy,
    ChannelInboundClearRequest,
    ChannelInboundContext,
    ChannelInboundEvidence,
    ChannelInboundRejectedError,
    ChannelInboundRejectionReason,
    ChannelMessageDispatcherProtocol,
    ChannelMessageDispatchOutcome,
    ChannelProviderTimeEvidence,
    ChannelSessionMapperProtocol,
    ChannelSessionMapping,
    ChannelTarget,
    InboundMessage,
    OutboundContent,
)
from .ingress import (
    PluginIngressEventHandler,
    PluginIngressEventRecord,
    PluginIngressHandlerRegistration,
)
from .history_imports import (
    HistoryImportEmptyError,
    HistoryImportLimitError,
    MonthRangeHistoryImporter,
    HistoryImportParseResult,
    HistoryImportRecord,
    HistoryImportSource,
    HistoryImporter,
    HistoryImporterSpec,
)
from .user_content import UserContentClearContext, UserContentClearRequest
from .contracts import (
    ActivationFlowSpec,
    ActivationFirstContextSpec,
    ContributionType,
    DeviceCollectorSpec,
    DerivedAssertionRuleSpec,
    ExtractionProfileSpec,
    ExtensionFieldOption,
    ExtensionFieldSpec,
    PluginContribution,
    PluginDisplayGroupSpec,
    PluginIdentifier,
    PluginManifest,
    PluginPackageState,
    PluginRegistryEntry,
    PluginRegistryIndex,
    PluginSettingsActionResult,
    PluginSettingsActionSpec,
    PluginSettingsResourcePayload,
    PluginSettingsResourceSpec,
    SettingsUIBlockSpec,
    SuggestionSurfaceSpec,
    SuggestionSurfacesSpec,
    SummaryProfileSpec,
    TemporalSummaryFeatureBudget,
    TemporalSummarySourceFeatures,
)
from .i18n import (
    DEFAULT_LANGUAGE,
    LANGUAGE_ALIASES,
    PluginI18n,
    get_current_language,
    set_current_language,
)
from .logging import configure_basic_logging, get_logger
from .fs import list_managed_directory_names, path_is_link
from .package_identity import (
    CanonicalPackagePath,
    ConflictingPackageIdentityPathError,
    INSTALLED_PACKAGE_IDENTITY_PROFILE,
    InvalidPackageIdentityPathError,
    PACKAGE_IDENTITY_DOMAIN,
    PACKAGE_IDENTITY_RECORD_DOMAIN,
    PACKAGE_IDENTITY_VERSION,
    PackageIdentityBuildError,
    PackageIdentityBuilder,
    PackageIdentityContractError,
    PackageIdentityFile,
    PackageFile,
    PortablePathTracker,
    SOURCE_PACKAGE_IDENTITY_PROFILE,
    WINDOWS_FORBIDDEN_PATH_CHARACTERS,
    WINDOWS_RESERVED_PATH_STEMS,
    canonicalize_package_path,
    compute_package_identity_sha256,
    normalize_package_path_component,
    windows_path_component_issue,
)
from .sources import (
    ActivityFacet,
    ContentBlock,
    L2BatchPolicy,
    PluginRuntimePaths,
    PullSource,
    SourceActivity,
    Source,
    SourceMemoryPolicy,
    SourceNarration,
    SourceIngestionMetadata,
    SourceOutput,
    SourceOutputMetadata,
    SourceSpec,
    SourceSyncContext,
    TimelinePresentation,
)
from .subprocess import (
    DEFAULT_REGISTRY_PATH,
    ManagedSubprocess,
    RegistryEntry,
)
from .tools import (
    ParameterType,
    Tool,
    ToolErrorCode,
    ToolExecutionContext,
    ToolParameter,
    ToolResult,
    ToolSchema,
)
from .versioning import (
    MAX_PLUGIN_VERSION_LENGTH,
    PLUGIN_VERSION_PATTERN,
    PluginVersion,
    is_plugin_version_newer,
    parse_plugin_version,
)
from .capabilities import (
    AskUserRequest,
    AskUserResult,
    MemoryFinding,
    MemorySearchRequest,
    MemorySearchResult,
)

from .host_services import HostServices, RemoteHostServices
from .source_watch import SourceEmitter

__version__ = SDK_VERSION

__all__ = [
    "StorageProvider", "StorageProviderSpec", "StorageOpen", "StorageOpened",
    "StorageCall", "StorageResult",
    "EndpointRef", "IngressContext",
    "AudioClip", "AudioOutputChannel", "AudioOutputTarget", "AudioTargetInfo", "AudioPlaybackReceipt",
    "AudioPlaybackState",
    "PluginContext",
    "PluginCredentials",
    "HookContext",
    "HookDecision",
    "HookEventType",
    "HookOutcome",
    "HookHandler",
    "WebSearchHit",
    "WebSearchRequest",
    "WebSearchResult",
    "WebSearchProvider",
    "ProviderUsage",
    "ProviderToolCall",
    "ModelRequest",
    "ModelResult",
    "ModelEvent",
    "ExternalAgentRequest",
    "ExternalAgentResult",
    "ExternalAgentEvent",
    "ModelProvider",
    "ExternalAgentProvider",
    "ExternalAgentStream",
    "SDK_VERSION", "PLUGIN_PROTOCOL_VERSION", "PluginConnection", "ConnectionStatus",
    "CapabilityGrant", "InvocationIdentity", "ResourceRef", "SourceChange",
    "SourceCoverage", "SourceCoverageScope", "SourceScope", "QueryableSource", "SourceQueryCapabilities",
    "SourceQueryRequest", "SourceQueryResult", "SourceEvidence",
    "SourceChangeBatch", "CapabilityReadiness", "OperationSpec", "OperationResult",
    "PluginHandshake",
    # Core base class
    "Plugin",
    # Delivery types (Phase G)
    "DeliveryContent",
    "DeliveryReceipt",
    # Control-plane types (Phase H+2 — approval fanout)
    "ControlRequest",
    # Channels
    "Channel",
    "ChannelConfig",
    "ChannelCursorClearProof",
    "ChannelInboundClearStrategy",
    "ChannelInboundClearRequest",
    "ChannelInboundContext",
    "ChannelInboundEvidence",
    "ChannelInboundRejectedError",
    "ChannelInboundRejectionReason",
    "ChannelMessageDispatcherProtocol",
    "ChannelMessageDispatchOutcome",
    "ChannelProviderTimeEvidence",
    "ChannelSessionMapperProtocol",
    "ChannelSessionMapping",
    "ChannelTarget",
    "InboundMessage",
    "OutboundContent",
    # Ingress
    "PluginIngressEventHandler",
    "PluginIngressEventRecord",
    "PluginIngressHandlerRegistration",
    # One-shot history import adapters
    "HistoryImportEmptyError",
    "HistoryImportLimitError",
    "MonthRangeHistoryImporter",
    "HistoryImportParseResult",
    "HistoryImportRecord",
    "HistoryImportSource",
    "HistoryImporter",
    "HistoryImporterSpec",
    # User-content clear lifecycle
    "UserContentClearContext",
    "UserContentClearRequest",
    # Source
    "ActivityFacet",
    "ContentBlock",
    "L2BatchPolicy",
    "PluginRuntimePaths",
    "PullSource",
    "SourceActivity",
    "Source",
    "SourceMemoryPolicy",
    "SourceNarration",
    "SourceIngestionMetadata",
    "SourceOutput",
    "SourceOutputMetadata",
    "SourceSpec",
    "SourceSyncContext",
    "TimelinePresentation",
    # Field / settings specs
    "ExtensionFieldOption",
    "ExtensionFieldSpec",
    "ActivationFirstContextSpec",
    "ActivationFlowSpec",
    "SettingsUIBlockSpec",
    "PluginSettingsActionSpec",
    "PluginSettingsActionResult",
    "PluginSettingsResourceSpec",
    "PluginSettingsResourcePayload",
    "SuggestionSurfaceSpec",
    "SuggestionSurfacesSpec",
    # Manifest and registry
    "ContributionType",
    "DerivedAssertionRuleSpec",
    "ExtractionProfileSpec",
    "PluginContribution",
    "PluginDisplayGroupSpec",
    "DeviceCollectorSpec",
    "PluginManifest",
    "PluginIdentifier",
    "PluginPackageState",
    "PluginRegistryEntry",
    "PluginRegistryIndex",
    "SummaryProfileSpec",
    "TemporalSummaryFeatureBudget",
    "TemporalSummarySourceFeatures",
    # Tools
    "ParameterType",
    "Tool",
    "ToolErrorCode",
    "ToolExecutionContext",
    "ToolParameter",
    "ToolResult",
    "ToolSchema",
    # Capabilities
    "AskUserRequest",
    "AskUserResult",
    "MemoryFinding",
    "MemorySearchRequest",
    "MemorySearchResult",
    "HostServices",
    "RemoteHostServices",
    "SourceEmitter",
    # i18n
    "PluginI18n",
    "DEFAULT_LANGUAGE",
    "LANGUAGE_ALIASES",
    "get_current_language",
    "set_current_language",
    # logging
    "configure_basic_logging",
    "get_logger",
    # Managed filesystem safety
    "list_managed_directory_names",
    "path_is_link",
    # Subprocess management (crash-resistant child process lifecycle)
    "ManagedSubprocess",
    "RegistryEntry",
    "DEFAULT_REGISTRY_PATH",
    # Plugin package versions
    "MAX_PLUGIN_VERSION_LENGTH",
    "PLUGIN_VERSION_PATTERN",
    "PluginVersion",
    "is_plugin_version_newer",
    "parse_plugin_version",
    # Plugin package identity
    "CanonicalPackagePath",
    "ConflictingPackageIdentityPathError",
    "INSTALLED_PACKAGE_IDENTITY_PROFILE",
    "InvalidPackageIdentityPathError",
    "PACKAGE_IDENTITY_DOMAIN",
    "PACKAGE_IDENTITY_RECORD_DOMAIN",
    "PACKAGE_IDENTITY_VERSION",
    "PackageIdentityBuildError",
    "PackageIdentityBuilder",
    "PackageIdentityContractError",
    "PackageIdentityFile",
    "PackageFile",
    "PortablePathTracker",
    "SOURCE_PACKAGE_IDENTITY_PROFILE",
    "WINDOWS_FORBIDDEN_PATH_CHARACTERS",
    "WINDOWS_RESERVED_PATH_STEMS",
    "canonicalize_package_path",
    "compute_package_identity_sha256",
    "normalize_package_path_component",
    "windows_path_component_issue",
    # Version
    "__version__",
]
