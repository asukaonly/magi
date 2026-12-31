import { createRef, useState } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const {
  appendMarkdownMock,
  confirmMock,
  deleteMock,
  getMock,
  getRegistryMock,
  getSourcePreviewMock,
  listImportersMock,
  openExternalUrlMock,
  pickDirectoryMock,
  pickHistoryImportFilesMock,
  pickMarkdownFilesMock,
  previewImporterMock,
  previewMock,
  resumeMock,
  updateSelectionMock,
} = vi.hoisted(() => ({
  appendMarkdownMock: vi.fn(),
  confirmMock: vi.fn(),
  deleteMock: vi.fn(),
  getMock: vi.fn(),
  getRegistryMock: vi.fn(),
  getSourcePreviewMock: vi.fn(),
  listImportersMock: vi.fn(),
  openExternalUrlMock: vi.fn(),
  pickDirectoryMock: vi.fn(),
  pickHistoryImportFilesMock: vi.fn(),
  pickMarkdownFilesMock: vi.fn(),
  previewImporterMock: vi.fn(),
  previewMock: vi.fn(),
  resumeMock: vi.fn(),
  updateSelectionMock: vi.fn(),
}));

const translateMock = vi.hoisted(() =>
  vi.fn((key: string, options?: { count?: number }) =>
      key.startsWith("firstContext.history.identity.") && options?.count !== undefined
        ? `${key} ${options.count}`
        : key,
  ),
);

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: translateMock,
    i18n: {
      language: "zh-CN",
      resolvedLanguage: "zh-CN",
    },
  }),
}));

vi.mock("@/runtime/file-transfers", () => ({
  uploadMarkdownFolder: (...args: unknown[]) => pickDirectoryMock(...args),
  uploadHistoryFiles: (...args: unknown[]) => pickHistoryImportFilesMock(...args),
  uploadMarkdownFiles: (...args: unknown[]) => pickMarkdownFilesMock(...args),
}));
vi.mock("@/runtime/desktop", () => ({
  openExternalUrl: (...args: unknown[]) => openExternalUrlMock(...args),
}));

vi.mock("@/api/modules/historyImports", () => ({
  historyImportsApi: {
    appendMarkdown: (...args: unknown[]) => appendMarkdownMock(...args),
    previewMarkdown: (...args: unknown[]) => previewMock(...args),
    previewWithImporter: (...args: unknown[]) => previewImporterMock(...args),
    listImporters: (...args: unknown[]) => listImportersMock(...args),
    get: (...args: unknown[]) => getMock(...args),
    getSourcePreview: (...args: unknown[]) => getSourcePreviewMock(...args),
    confirm: (...args: unknown[]) => confirmMock(...args),
    resume: (...args: unknown[]) => resumeMock(...args),
    delete: (...args: unknown[]) => deleteMock(...args),
    updateSelection: (...args: unknown[]) => updateSelectionMock(...args),
  },
}));

vi.mock("@/api/modules/plugins", () => ({
  pluginsApi: {
    getRegistry: (...args: unknown[]) => getRegistryMock(...args),
  },
}));

import HistoryImportFlow, { type HistoryImportFlowHandle } from "@/components/history-imports/HistoryImportFlow";
import type { HistoryImportJob } from "@/api/modules/historyImports";
import { usePluginInstallPanelStore } from "@/stores/pluginInstallPanel";

function deferred<T>(): {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason?: unknown) => void;
} {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function documentPreview(): HistoryImportJob {
  return {
    job_id: "him-1",
    source_type: "markdown",
    connection_id: null,
    importer_plugin_id: null,
    importer_id: null,
    source_ids: ["notes.md"],
    included_source_ids: ["notes.md"],
    detected_kind: "document",
    status: "preview_ready",
    total_records: 1,
    meaningful_records: 1,
    quick_target_records: 200,
    quick_max_records: 500,
    quick_imported_count: 0,
    imported_count: 0,
    projection_target_count: 0,
    projected_count: 0,
    self_participant_ids: [],
    warning_summary: {
      total_count: 0,
      codes: [],
      truncated: false,
    },
    quick_ready: false,
    error_code: null,
    created_at: 1_800_000_000,
    updated_at: 1_800_000_000,
    participants: [
      {
        participant_id: "__document_author__",
        display_name: "Document author",
        is_document_author: true,
        message_count: 1,
        meaningful_count: 1,
        sample: "# Notes\n\nMe: I started learning pottery.",
      },
    ],
    sources: [
      {
        source_id: "notes.md",
        source_name: "notes.md",
        detected_kind: "document",
        record_count: 1,
        meaningful_count: 1,
        first_event_at: 1_800_000_000,
        last_event_at: 1_800_000_000,
        timestamp_confidence: "file_mtime",
        sample: "# Notes\n\nMe: I started learning pottery.",
        included: true,
      },
    ],
    preview_records: [
      {
        source_id: "notes.md",
        source_name: "notes.md",
        session_id: "session-1",
        session_seq: 0,
        speaker_id: "__document_author__",
        speaker_name: "__document_author__",
        is_document_author: true,
        content: "# Notes\n\nMe: I started learning pottery.\n\nAlice: What do you like about it?",
        event_at: 1_800_000_000,
        timestamp_confidence: "file_mtime",
      },
    ],
  };
}

function readyJob(): HistoryImportJob {
  return {
    ...documentPreview(),
    status: "ready",
    quick_imported_count: 1,
    imported_count: 1,
    projection_target_count: 1,
    self_participant_ids: ["__document_author__"],
    quick_ready: true,
  };
}

function conversationPreview(): HistoryImportJob {
  return {
    ...documentPreview(),
    job_id: "him-chatgpt",
    source_type: "chatgpt_export",
    importer_plugin_id: "chatgpt-history",
    connection_id: "archive-connection",
    importer_id: "chatgpt_export",
    source_ids: ["conversation-1"],
    included_source_ids: ["conversation-1"],
    detected_kind: "chat",
    total_records: 3,
    meaningful_records: 3,
    participants: [
      {
        participant_id: "user",
        display_name: "You",
        is_document_author: false,
        message_count: 2,
        meaningful_count: 2,
        sample: "I have been learning pottery.",
      },
      {
        participant_id: "assistant",
        display_name: "ChatGPT",
        is_document_author: false,
        message_count: 1,
        meaningful_count: 1,
        sample: "What have you enjoyed about it?",
      },
    ],
    sources: [
      {
        source_id: "conversation-1",
        source_name: "Learning pottery",
        detected_kind: "chat",
        record_count: 3,
        meaningful_count: 3,
        first_event_at: 1_800_000_000,
        last_event_at: 1_800_000_100,
        timestamp_confidence: "exact",
        sample: "I have been learning pottery.",
        included: true,
      },
    ],
    preview_records: [
      {
        source_id: "conversation-1",
        source_name: "Learning pottery",
        session_id: "conversation-1",
        session_seq: 0,
        speaker_id: "user",
        speaker_name: "You",
        is_document_author: false,
        content: "I have been learning pottery.",
        event_at: 1_800_000_000,
        timestamp_confidence: "exact",
      },
    ],
  };
}

function groupPreview(count: number): HistoryImportJob {
  return {
    ...conversationPreview(),
    job_id: `him-group-${count}`,
    participants: Array.from({ length: count }, (_, index) => ({
      participant_id: `internal-${index + 1}`,
      display_name: `Member ${index + 1}`,
      is_document_author: false,
      message_count: count - index,
      meaningful_count: 1,
      sample: index === 24 ? "My pottery project" : "Hello",
    })),
  };
}

const monthlyImporter = {
  plugin_id: "qq-history",
  importer_id: "qq_export",
  connection_id: "qq",
  connection_display_name: "QQ",
  display_name: "QQ archive",
  display_name_i18n: {},
  description: "Import JSON",
  description_i18n: {},
  accepted_extensions: ["json"],
  participant_identity_scope: "export",
  export_help_url: null,
  month_timezone: "Asia/Shanghai",
};

describe("FirstContextHistoryImport", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    pickMarkdownFilesMock.mockResolvedValue(["/tmp/notes.md"]);
    pickHistoryImportFilesMock.mockResolvedValue([]);
    pickDirectoryMock.mockResolvedValue([]);
    openExternalUrlMock.mockResolvedValue(undefined);
    listImportersMock.mockResolvedValue([]);
    getRegistryMock.mockResolvedValue({
      plugins: [],
      registry_version: "5",
      install_fingerprint: "registry-fingerprint",
    });
    usePluginInstallPanelStore.getState().closePanel();
    previewMock.mockResolvedValue(documentPreview());
    appendMarkdownMock.mockResolvedValue({
      job: documentPreview(),
      added_source_count: 0,
      duplicate_source_count: 1,
    });
    confirmMock.mockResolvedValue(readyJob());
    getMock.mockResolvedValue(readyJob());
    getSourcePreviewMock.mockResolvedValue({
      source_id: "notes.md",
      source_name: "notes.md",
      detected_kind: "document",
      records: documentPreview().preview_records,
      truncated: false,
    });
    deleteMock.mockResolvedValue(undefined);
    resumeMock.mockResolvedValue({
      ...readyJob(),
      status: "running",
    });
    updateSelectionMock.mockImplementation(
      async (_jobId: string, includedSourceIds: string[]) => ({
        ...documentPreview(),
        included_source_ids: includedSourceIds,
        sources: documentPreview().sources.map((source) => ({
          ...source,
          included: includedSourceIds.includes(source.source_id),
        })),
      }),
    );
  });

  it("previews Markdown as personal writing and reaches quick-ready", async () => {
    const user = userEvent.setup();
    const onJobUpdate = vi.fn();
    render(
      <HistoryImportFlow onJobUpdate={onJobUpdate} />,
    );

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.picker.files",
      }),
    );
    expect(await screen.findByTestId("history-import-preview")).toBeInTheDocument();
    const sourceList = screen.getByTestId("history-import-source-list");
    expect(sourceList).not.toHaveClass("max-h-[360px]");
    expect(sourceList).not.toHaveClass("overflow-y-auto");
    expect(previewMock).toHaveBeenCalledWith(["/tmp/notes.md"]);
    expect(
      screen.getByRole("button", {
        name: "firstContext.history.preview.previewFile",
      }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("firstContext.history.preview.meaningfulRecords"),
    ).not.toBeInTheDocument();

    const sourceCheckbox = screen.getByRole("checkbox", {
      name: "firstContext.history.preview.includeFile",
    });
    expect(sourceCheckbox).toBeChecked();
    expect(
      screen.queryByText("firstContext.history.identity.title"),
    ).not.toBeInTheDocument();

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.preview.confirm",
      }),
    );
    expect(confirmMock).toHaveBeenCalledWith("him-1", {
      confirmPersonalWriting: true,
      includedSourceIds: ["notes.md"],
      selfParticipantIds: [],
    });
    expect(await screen.findByTestId("history-import-ready")).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.ready.stages.source.saved"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.ready.stages.memoryHandoff.sending"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(onJobUpdate).toHaveBeenLastCalledWith(
      expect.objectContaining({
        job_id: "him-1",
        quick_ready: true,
        quick_imported_count: 1,
      }),
    );
  });

  it("imports a platform export only after conversation and identity review", async () => {
    const user = userEvent.setup();
    listImportersMock.mockResolvedValue([
      {
        plugin_id: "chatgpt-history",
        connection_id: "archive-connection",
        importer_id: "chatgpt_export",
        display_name: "ChatGPT",
        display_name_i18n: { "zh-CN": "ChatGPT 历史" },
        description: "Import conversations from an official ChatGPT export.",
        description_i18n: { "zh-CN": "导入官方对话记录。" },
        month_timezone: null,
        accepted_extensions: ["zip", "json"],
        export_help_url: "https://example.com/export",
      },
    ]);
    pickHistoryImportFilesMock.mockResolvedValue(["/tmp/chatgpt-export.zip"]);
    previewImporterMock.mockResolvedValue(conversationPreview());
    confirmMock.mockResolvedValue({
      ...conversationPreview(),
      status: "ready",
      quick_ready: true,
      quick_imported_count: 2,
      imported_count: 2,
      projection_target_count: 2,
      self_participant_ids: ["user"],
    });

    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    expect(await screen.findByText("ChatGPT 历史")).toBeInTheDocument();
    expect(screen.getByText("导入官方对话记录。")).toBeInTheDocument();
    expect(screen.queryByText("ChatGPT")).not.toBeInTheDocument();
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.platform.choose",
      }),
    );

    expect(pickHistoryImportFilesMock).toHaveBeenCalledWith(
      ["zip", "json"],
    );
    expect(previewImporterMock).toHaveBeenCalledWith({
      pluginId: "chatgpt-history",
      connectionId: "archive-connection",
      importerId: "chatgpt_export",
      resourceIds: ["/tmp/chatgpt-export.zip"],
    });
    expect(
      await screen.findByText("firstContext.history.identity.title"),
    ).toBeInTheDocument();
    const confirm = screen.getByRole("button", {
      name: "firstContext.history.preview.confirm",
    });
    expect(confirm).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: /You/ }));
    expect(confirm).toBeEnabled();
    await user.click(confirm);

    expect(confirmMock).toHaveBeenCalledWith("him-chatgpt", {
      confirmPersonalWriting: false,
      includedSourceIds: ["conversation-1"],
      selfParticipantIds: ["user"],
    });
  });

  it("keeps a small participant list free of search controls", async () => {
    getMock.mockResolvedValue(groupPreview(8));
    render(<HistoryImportFlow initialJobId="him-group-8" onJobUpdate={vi.fn()} />);
    await screen.findByText("Member 8");
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
    expect(screen.queryByText(/identity.showMore/)).not.toBeInTheDocument();
  });

  it("keeps selected identities visible when folding and only searches public labels and samples", async () => {
    const user = userEvent.setup();
    getMock.mockResolvedValue(groupPreview(30));
    const { rerender } = render(<HistoryImportFlow initialJobId="him-group-30" onJobUpdate={vi.fn()} />);
    const search = await screen.findByRole("searchbox", { name: "firstContext.history.identity.searchLabel" });
    const names = () => screen.getAllByRole("checkbox", { name: /Member / });
    expect(names()).toHaveLength(20);
    await user.click(screen.getByRole("button", { name: "firstContext.history.identity.showMore 10" }));
    expect(names()).toHaveLength(30);
    await user.click(screen.getByRole("button", { name: "firstContext.history.identity.showLess" }));
    expect(names()).toHaveLength(20);

    fireEvent.change(search, { target: { value: "internal-25" } });
    expect(screen.getByText("firstContext.history.identity.noMatches")).toBeInTheDocument();
    expect(screen.queryByText("firstContext.history.identity.empty")).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: "  MEMBER 25  " } });
    expect(names()).toHaveLength(1);
    expect(screen.getByText("Member 25")).toBeInTheDocument();
    fireEvent.change(search, { target: { value: "Pottery" } });
    await user.click(screen.getByRole("checkbox", { name: /Member 25/ }));
    await user.clear(search);
    expect(names()).toHaveLength(21);
    expect(screen.getByRole("checkbox", { name: /Member 25/ })).toBeChecked();
    expect(screen.getByText("firstContext.history.identity.showMore 9")).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: /Member 2 / }));
    expect(screen.getByText("firstContext.history.identity.selected 2")).toBeInTheDocument();

    await user.click(screen.getByText("firstContext.history.identity.showMore 9"));
    fireEvent.change(search, { target: { value: "pottery" } });
    getMock.mockResolvedValue(groupPreview(40));
    rerender(<HistoryImportFlow initialJobId="him-group-40" onJobUpdate={vi.fn()} />);
    expect(await screen.findByRole("searchbox")).toHaveValue("");
    expect(names()).toHaveLength(20);
    expect(screen.getByText("firstContext.history.identity.showMore 20")).toBeInTheDocument();
  });

  it("shows localized importer names when a connection offers multiple formats", async () => {
    const importer = {
      plugin_id: "platform-history", connection_id: "shared", connection_display_name: "Shared account",
      display_name: "Archive", description: "", description_i18n: {}, accepted_extensions: ["json"],
      participant_identity_scope: "export", export_help_url: null, month_timezone: null,
    };
    listImportersMock.mockResolvedValue([
      { ...importer, importer_id: "groups", display_name_i18n: { "zh-CN": "群聊记录" } },
      { ...importer, importer_id: "private", display_name_i18n: { "zh-CN": "私聊记录" } },
    ]);
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
    expect(await screen.findByText("群聊记录")).toBeInTheDocument();
    expect(screen.getByText("私聊记录")).toBeInTheDocument();
    expect(screen.queryByText("Shared account")).not.toBeInTheDocument();
  });

  it.each([
    ["2025-04", "2025-09", { startMonth: "2025-04", endMonth: "2025-09" }],
    ["2025-04", "2025-04", { startMonth: "2025-04", endMonth: "2025-04" }],
    ["2025-09", "", { startMonth: "2025-09" }],
    ["", "2025-04", { endMonth: "2025-04" }],
    ["", "", {}],
  ] as const)("chooses months %s to %s before uploading an archive", async (start, end, range) => {
    const user = userEvent.setup();
    listImportersMock.mockResolvedValue([monthlyImporter]);
    pickHistoryImportFilesMock.mockResolvedValue(["archive"]);
    previewImporterMock.mockResolvedValue(groupPreview(9));
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "firstContext.history.platform.chooseRange" }));
    fireEvent.change(screen.getByLabelText("firstContext.history.platform.startMonth"), { target: { value: start } });
    fireEvent.change(screen.getByLabelText("firstContext.history.platform.endMonth"), { target: { value: end } });
    expect(pickHistoryImportFilesMock).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "firstContext.history.platform.choose" }));
    expect(pickHistoryImportFilesMock).toHaveBeenCalledWith(["json"]);
    expect(previewImporterMock).toHaveBeenCalledWith({
      pluginId: "qq-history", importerId: "qq_export", connectionId: "qq",
      resourceIds: ["archive"], ...range,
    });
    expect(await screen.findByRole("searchbox")).toBeInTheDocument();
  });

  it("blocks reversed bounds and clears them when changing the import connection", async () => {
    const user = userEvent.setup();
    listImportersMock.mockResolvedValue([
      monthlyImporter,
      { ...monthlyImporter, connection_id: "another", connection_display_name: "Another" },
    ]);
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
    const [first, second] = await screen.findAllByRole("button", { name: "firstContext.history.platform.chooseRange" });
    await user.click(first);
    fireEvent.change(screen.getByLabelText("firstContext.history.platform.startMonth"), { target: { value: "2025-09" } });
    fireEvent.change(screen.getByLabelText("firstContext.history.platform.endMonth"), { target: { value: "2025-04" } });
    expect(screen.getByRole("alert")).toHaveTextContent("history_importer_invalid_month_range");
    expect(screen.getByRole("button", { name: "firstContext.history.platform.choose" })).toBeDisabled();
    expect(pickHistoryImportFilesMock).not.toHaveBeenCalled();
    await user.click(second);
    expect(screen.getByLabelText("firstContext.history.platform.startMonth")).toHaveValue("");
    expect(screen.getByLabelText("firstContext.history.platform.endMonth")).toHaveValue("");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(first).toHaveAttribute("aria-expanded", "false");
  });

  it("retains the month range for reducing an oversized preview", async () => {
    const user = userEvent.setup();
    listImportersMock.mockResolvedValue([monthlyImporter]);
    pickHistoryImportFilesMock.mockResolvedValue(["archive"]);
    previewImporterMock.mockRejectedValueOnce({ details: "history_importer_output_too_large" });
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "firstContext.history.platform.chooseRange" }));
    fireEvent.change(screen.getByLabelText("firstContext.history.platform.startMonth"), { target: { value: "2025-01" } });
    const choose = screen.getByRole("button", { name: "firstContext.history.platform.choose" });
    await user.click(choose);
    expect(await screen.findByRole("alert")).toHaveTextContent("history_importer_output_too_large");
    expect(screen.getByLabelText("firstContext.history.platform.startMonth")).toHaveValue("2025-01");
    expect(choose).toBeEnabled();
  });

  it("summarizes omitted platform content without exposing warning details", async () => {
    const user = userEvent.setup();
    listImportersMock.mockResolvedValue([
      {
        plugin_id: "chatgpt-history",
        connection_id: "archive-connection",
        importer_id: "chatgpt_export",
        display_name: "ChatGPT",
        display_name_i18n: {},
        description: "Import conversations from an official export.",
        description_i18n: {},
        month_timezone: null,
        accepted_extensions: ["zip", "json"],
        export_help_url: null,
      },
    ]);
    pickHistoryImportFilesMock.mockResolvedValue(["/tmp/chatgpt-export.zip"]);
    previewImporterMock.mockResolvedValue({
      ...conversationPreview(),
      warning_summary: {
        total_count: 3,
        codes: ["attachment_skipped", "unsupported_message"],
        truncated: true,
      },
    });

    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
    await user.click(
      await screen.findByRole("button", {
        name: "firstContext.history.platform.choose",
      }),
    );

    expect(
      await screen.findByText(
        "firstContext.history.preview.omittedContentNotice",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("attachment_skipped")).not.toBeInTheDocument();
    expect(screen.queryByText("unsupported_message")).not.toBeInTheDocument();
  });

  it("clears a hidden identity when its conversation leaves the selection", async () => {
    const user = userEvent.setup();
    listImportersMock.mockResolvedValue([
      {
        plugin_id: "chatgpt-history",
        connection_id: "archive-connection",
        importer_id: "chatgpt_export",
        display_name: "ChatGPT",
        display_name_i18n: {},
        description: "Import conversations from an official export.",
        description_i18n: {},
        month_timezone: null,
        accepted_extensions: ["zip", "json"],
        export_help_url: null,
      },
    ]);
    pickHistoryImportFilesMock.mockResolvedValue(["/tmp/chatgpt-export.zip"]);
    previewImporterMock.mockResolvedValue(conversationPreview());
    updateSelectionMock.mockImplementation(
      async (_jobId: string, includedSourceIds: string[]) => ({
        ...conversationPreview(),
        included_source_ids: includedSourceIds,
        participants: includedSourceIds.length > 0
          ? conversationPreview().participants
          : [],
        sources: conversationPreview().sources.map((source) => ({
          ...source,
          included: includedSourceIds.includes(source.source_id),
        })),
      }),
    );

    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
    await user.click(
      await screen.findByRole("button", {
        name: "firstContext.history.platform.choose",
      }),
    );
    await user.click(await screen.findByRole("checkbox", { name: /You/ }));

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.preview.invertSelection",
      }),
    );
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.preview.selectAll",
      }),
    );

    expect(await screen.findByRole("checkbox", { name: /You/ })).not.toBeChecked();
    expect(
      screen.getByRole("button", {
        name: "firstContext.history.preview.confirm",
      }),
    ).toBeDisabled();
  });

  it.each([
    [
      "unknown",
      "firstContext.history.preview.missingTime",
      "firstContext.history.sourcePreview.timeMissing",
    ],
    [
      "inferred",
      "firstContext.history.preview.approximateTime",
      "firstContext.history.sourcePreview.timeApproximate",
    ],
  ])(
    "does not present %s conversation timestamps as exact time",
    async (timestampConfidence, sourceTimeLabel, recordTimeLabel) => {
      const user = userEvent.setup();
      listImportersMock.mockResolvedValue([
        {
          plugin_id: "chatgpt-history",
          connection_id: "archive-connection",
          importer_id: "chatgpt_export",
          display_name: "ChatGPT",
          display_name_i18n: {},
          description: "Import conversations from an official export.",
          description_i18n: {},
          month_timezone: null,
          accepted_extensions: ["zip", "json"],
          export_help_url: null,
        },
      ]);
      const nonExactTimeJob = conversationPreview();
      nonExactTimeJob.sources = nonExactTimeJob.sources.map((source) => ({
        ...source,
        first_event_at: 0,
        last_event_at: 0,
        timestamp_confidence: timestampConfidence,
      }));
      nonExactTimeJob.preview_records = nonExactTimeJob.preview_records.map(
        (record) => ({
          ...record,
          event_at: 0,
          timestamp_confidence: timestampConfidence,
        }),
      );
      pickHistoryImportFilesMock.mockResolvedValue(["/tmp/chatgpt-export.zip"]);
      previewImporterMock.mockResolvedValue(nonExactTimeJob);
      getSourcePreviewMock.mockResolvedValue({
        source_id: "conversation-1",
        source_name: "Learning pottery",
        detected_kind: "chat",
        records: nonExactTimeJob.preview_records,
        truncated: false,
      });

      render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
      await user.click(
        await screen.findByRole("button", {
          name: "firstContext.history.platform.choose",
        }),
      );

      expect(await screen.findByText(sourceTimeLabel)).toBeInTheDocument();
      await user.click(
        screen.getByRole("button", {
          name: "firstContext.history.preview.previewFile",
        }),
      );
      expect(await screen.findByText(recordTimeLabel)).toBeInTheDocument();
      expect(screen.queryByText(/1970/)).not.toBeInTheDocument();
    },
  );

  it("offers an install action for an uninstalled platform importer", async () => {
    const user = userEvent.setup();
    getRegistryMock.mockResolvedValue({
      plugins: [
        {
          plugin_id: "chatgpt-history",
          name: "ChatGPT history",
          name_i18n: { "zh-CN": "ChatGPT 对话记录" },
          version: "0.1.0",
          description: "Import an official account export.",
          description_i18n: { "zh-CN": "导入官方账号导出文件。" },
          author: "Magi",
          icon: "lucide:messages-square",
          official: true,
          contribution_types: ["history_importer"],
          platforms: ["darwin", "windows", "linux"],
          min_sdk_version: "0.1.0",
          homepage: "",
          repository: "",
          path: "chatgpt-history",
          installed: false,
          installed_version: null,
          update_available: false,
          capabilities: [],
        },
        {
          plugin_id: "untrusted-history",
          name: "Untrusted history",
          name_i18n: {},
          version: "0.1.0",
          description: "Not eligible for onboarding installation.",
          description_i18n: {},
          author: "Unknown",
          official: false,
          contribution_types: ["history_importer"],
          platforms: ["darwin"],
          min_sdk_version: "0.1.0",
          homepage: "",
          repository: "",
          path: "untrusted-history",
          installed: false,
          installed_version: null,
          update_available: false,
          capabilities: [],
        },
      ],
      registry_version: "5",
      install_fingerprint: "registry-fingerprint",
    });

    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    expect(await screen.findByText("ChatGPT 对话记录")).toBeInTheDocument();
    expect(screen.queryByText("Untrusted history")).not.toBeInTheDocument();
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.platform.install",
      }),
    );

    expect(usePluginInstallPanelStore.getState()).toMatchObject({
      open: true,
      pluginId: "chatgpt-history",
      installMode: true,
      context: "history_import",
    });
  });

  it("offers an enable action when an installed importer is not registered", async () => {
    const user = userEvent.setup();
    getRegistryMock.mockResolvedValue({
      plugins: [
        {
          plugin_id: "platform-history",
          name: "Platform history",
          name_i18n: {},
          version: "0.1.0",
          description: "Import an account export.",
          description_i18n: {},
          author: "Magi",
          icon: "lucide:messages-square",
          official: true,
          contribution_types: ["history_importer"],
          platforms: ["darwin", "windows", "linux"],
          min_sdk_version: "0.1.0",
          homepage: "",
          repository: "",
          path: "platform-history",
          installed: true,
          installed_version: "0.1.0",
          update_available: false,
          capabilities: [],
        },
      ],
      registry_version: "5",
      install_fingerprint: "registry-fingerprint",
    });

    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    await user.click(
      await screen.findByRole("button", {
        name: "firstContext.history.platform.enable",
      }),
    );

    expect(usePluginInstallPanelStore.getState()).toMatchObject({
      open: true,
      pluginId: "platform-history",
      installMode: false,
      context: "history_import",
    });
  });

  it("restores the same job after leaving it and ignores superseded restorations", async () => {
    const first = deferred<HistoryImportJob>();
    const second = deferred<HistoryImportJob>();
    const restored = documentPreview();
    const onJobUpdate = vi.fn();
    getMock.mockResolvedValue(restored)
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);

    const view = render(<HistoryImportFlow initialJobId="him-1" onJobUpdate={onJobUpdate} />);
    view.rerender(<HistoryImportFlow initialJobId="him-2" onJobUpdate={onJobUpdate} />);
    view.rerender(<HistoryImportFlow initialJobId="him-1" onJobUpdate={onJobUpdate} />);
    expect(await screen.findByTestId("history-import-preview")).toBeInTheDocument();
    await act(async () => {
      first.resolve(readyJob());
      second.reject(new Error("stale restore"));
      await Promise.allSettled([first.promise, second.promise]);
    });
    expect(getMock.mock.calls.map(([id]) => id)).toEqual(["him-1", "him-2", "him-1"]);
    expect(onJobUpdate.mock.calls).toEqual([[restored]]);
    expect(screen.getByTestId("history-import-preview")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("drops a pending progress retry when switching jobs and stops polling on unmount", async () => {
    vi.useFakeTimers();
    try {
      const retry = deferred<HistoryImportJob>();
      const lastPoll = deferred<HistoryImportJob>();
      const preparing = { ...readyJob(), quick_ready: false };
      const next = { ...readyJob(), job_id: "him-2" };
      getMock.mockResolvedValueOnce(preparing)
        .mockRejectedValueOnce(new Error("offline"))
        .mockReturnValueOnce(retry.promise)
        .mockResolvedValueOnce(next)
        .mockReturnValueOnce(lastPoll.promise);
      const onJobUpdate = vi.fn();
      const view = render(<HistoryImportFlow initialJobId="him-1" onJobUpdate={onJobUpdate} />);
      await act(async () => {});
      await act(async () => { await vi.advanceTimersByTimeAsync(1_200); });
      const button = screen.getByRole("button", { name: "firstContext.history.ready.refreshProgress" });
      fireEvent.click(button);
      expect(button).toBeDisabled();
      fireEvent.click(button);
      await act(async () => { await vi.advanceTimersByTimeAsync(6_000); });
      expect(getMock).toHaveBeenCalledTimes(3);

      view.rerender(<HistoryImportFlow initialJobId="him-2" onJobUpdate={onJobUpdate} />);
      await act(async () => {
        retry.resolve(readyJob());
        await retry.promise;
      });
      expect(screen.getByTestId("history-import-ready")).toBeInTheDocument();
      await act(async () => { await vi.advanceTimersByTimeAsync(8_000); });
      expect(getMock).toHaveBeenCalledTimes(5);
      view.unmount();
      await act(async () => {
        lastPoll.resolve(next);
        await vi.advanceTimersByTimeAsync(6_000);
      });
      expect(onJobUpdate.mock.calls).toEqual([[preparing], [next]]);
      expect(getMock).toHaveBeenCalledTimes(5);
      const retrySignal = getMock.mock.calls[2][1] as AbortSignal;
      const lastSignal = getMock.mock.calls[4][1] as AbortSignal;
      expect(retrySignal.aborted).toBe(true);
      expect(lastSignal.aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops following a discarded import even while its parent retains the old ID", async () => {
    vi.useFakeTimers();
    try {
      const pending = deferred<HistoryImportJob>();
      const job = readyJob();
      const onJobUpdate = vi.fn();
      const ref = createRef<HistoryImportFlowHandle>();
      getMock.mockResolvedValueOnce(job).mockReturnValueOnce(pending.promise);
      render(<HistoryImportFlow ref={ref} initialJobId={job.job_id} onJobUpdate={onJobUpdate} />);
      await act(async () => {});
      await act(async () => { await vi.advanceTimersByTimeAsync(1_200); });
      expect(getMock).toHaveBeenCalledTimes(2);
      await act(async () => {
        const deletion = ref.current?.discard();
        pending.resolve(job);
        expect(await deletion).toBe(true);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(6_000);
      });
      expect(onJobUpdate.mock.calls).toEqual([[job], [null]]);
      expect(getMock).toHaveBeenCalledTimes(2);
      expect(screen.getByRole("button", { name: "firstContext.history.picker.files" })).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not offer to restore a discarded draft after another file selection fails", async () => {
    const user = userEvent.setup();
    getMock.mockResolvedValueOnce(documentPreview());
    pickMarkdownFilesMock.mockRejectedValueOnce(new Error("picker unavailable"));
    function PersistedDraft() {
      const [id, setId] = useState<string | null>("him-1");
      return <HistoryImportFlow initialJobId={id} onJobUpdate={(job) => setId(job?.job_id ?? null)} />;
    }
    render(<PersistedDraft />);
    await user.click(await screen.findByRole("button", { name: "firstContext.history.preview.chooseAgain" }));
    await user.click(await screen.findByRole("button", { name: "firstContext.history.picker.files" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("firstContext.history.errors.history_import_upload_failed");
    expect(screen.queryByRole("button", { name: "firstContext.history.restoreRetry" })).not.toBeInTheDocument();
    expect(getMock).toHaveBeenCalledTimes(1);
  });

  it("keeps a newly published preview when the parent persists its ID", async () => {
    const onJobUpdate = vi.fn();
    const view = render(<HistoryImportFlow onJobUpdate={onJobUpdate} />);
    fireEvent.click(screen.getByRole("button", { name: "firstContext.history.picker.files" }));
    expect(await screen.findByTestId("history-import-preview")).toBeInTheDocument();
    view.rerender(<HistoryImportFlow initialJobId="him-1" onJobUpdate={onJobUpdate} />);
    expect(screen.getByTestId("history-import-preview")).toBeInTheDocument();
    expect(getMock).not.toHaveBeenCalled();
    expect(onJobUpdate).toHaveBeenCalledTimes(1);
  });

  it("keeps the last progress visible and lets the user restart failed polling", async () => {
    const user = userEvent.setup();
    getMock
      .mockReset()
      .mockResolvedValueOnce(readyJob())
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue(readyJob());

    render(
      <HistoryImportFlow
        initialJobId="him-1"
        onJobUpdate={vi.fn()}
      />,
    );

    expect(await screen.findByTestId("history-import-ready")).toBeInTheDocument();
    expect(
      await screen.findByText("firstContext.history.ready.progressUnavailable", {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(screen.getByText("firstContext.history.ready.title")).toBeInTheDocument();

    getMock.mockResolvedValueOnce({
      ...readyJob(),
      status: "completed",
      projected_count: 1,
    });
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.ready.refreshProgress",
      }),
    );

    await waitFor(() => {
      expect(
        screen.queryByText("firstContext.history.ready.progressUnavailable"),
      ).not.toBeInTheDocument();
    });
    expect(getMock).toHaveBeenCalledTimes(3);
  });

  it("treats selecting a personal file as its authorship confirmation", async () => {
    const user = userEvent.setup();
    previewMock.mockResolvedValue({
      ...documentPreview(),
      detected_kind: "document",
      sources: [
        {
          ...documentPreview().sources[0],
          detected_kind: "document",
          timestamp_confidence: "file_mtime",
        },
      ],
      participants: [
        {
          participant_id: "__document_author__",
          display_name: "Document author",
          is_document_author: true,
          message_count: 1,
          meaningful_count: 1,
          sample: "A journal paragraph.",
        },
      ],
      preview_records: [
        {
          ...documentPreview().preview_records[0],
          is_document_author: true,
          speaker_name: "__document_author__",
          timestamp_confidence: "file_mtime",
        },
      ],
    } satisfies HistoryImportJob);

    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.picker.files",
      }),
    );
    const confirm = await screen.findByRole("button", {
      name: "firstContext.history.preview.confirm",
    });
    expect(confirm).toBeEnabled();
    expect(
      screen.getByText("firstContext.history.preview.approximateFileTime"),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("firstContext.history.writing.title"),
    ).not.toBeInTheDocument();

    await user.click(confirm);
    expect(confirmMock).toHaveBeenCalledWith("him-1", {
      confirmPersonalWriting: true,
      includedSourceIds: ["notes.md"],
      selfParticipantIds: [],
    });
  });

  it("previews one file in a side panel", async () => {
    const user = userEvent.setup();
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.picker.files",
      }),
    );
    await user.click(
      await screen.findByRole("button", {
        name: "firstContext.history.preview.previewFile",
      }),
    );

    expect(getSourcePreviewMock).toHaveBeenCalledWith(
      "him-1",
      "notes.md",
      expect.any(AbortSignal),
    );
    expect(
      await screen.findByText("Me: I started learning pottery."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.sourcePreview.description"),
    ).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.getByRole('button', {
      name: 'firstContext.history.preview.previewFile',
    })).toHaveFocus());
  });

  it("renders document previews as Markdown instead of raw text", async () => {
    const user = userEvent.setup();
    getSourcePreviewMock.mockResolvedValue({
      source_id: "notes.md",
      source_name: "notes.md",
      detected_kind: "document",
      records: [
        {
          ...documentPreview().preview_records[0],
          speaker_name: "__document_author__",
          is_document_author: true,
          content: "# 周末记录\n\n- 去了书店\n- 听了一张专辑",
        },
      ],
      truncated: false,
    });
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.picker.files",
      }),
    );
    await user.click(
      await screen.findByRole("button", {
        name: "firstContext.history.preview.previewFile",
      }),
    );

    expect(
      await screen.findByRole("heading", { level: 1, name: "周末记录" }),
    ).toBeInTheDocument();
    expect(screen.getByText("去了书店").tagName).toBe("LI");
    expect(screen.queryByText("# 周末记录")).not.toBeInTheDocument();
  });

  it("supports inverting the file selection to an empty set", async () => {
    const user = userEvent.setup();
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.picker.files",
      }),
    );
    const confirm = await screen.findByRole("button", {
      name: "firstContext.history.preview.confirm",
    });
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.preview.invertSelection",
      }),
    );

    await waitFor(() =>
      expect(updateSelectionMock).toHaveBeenCalledWith("him-1", []),
    );
    expect(confirm).toBeDisabled();
  });

  it("deletes the preview before choosing different files", async () => {
    const user = userEvent.setup();
    const onJobUpdate = vi.fn();
    render(<HistoryImportFlow onJobUpdate={onJobUpdate} />);

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.picker.files",
      }),
    );
    await screen.findByTestId("history-import-preview");

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.preview.chooseAgain",
      }),
    );

    await waitFor(() => expect(deleteMock).toHaveBeenCalledWith("him-1", { previewOnly: true }));
    expect(screen.getByTestId("history-import-empty")).toBeInTheDocument();
    expect(onJobUpdate).toHaveBeenLastCalledWith(null);
  });

  it("adds more Markdown files without replacing the current preview", async () => {
    const user = userEvent.setup();
    const addedSource = {
      ...documentPreview().sources[0],
      source_id: "journal.md",
      source_name: "journal.md",
    };
    appendMarkdownMock.mockResolvedValue({
      job: {
        ...documentPreview(),
        source_ids: ["notes.md", "journal.md"],
        included_source_ids: ["notes.md", "journal.md"],
        total_records: 2,
        meaningful_records: 2,
        sources: [documentPreview().sources[0], addedSource],
      },
      added_source_count: 1,
      duplicate_source_count: 1,
    });
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    await user.click(
      screen.getByRole("button", { name: "firstContext.history.picker.files" }),
    );
    await screen.findByTestId("history-import-preview");
    pickMarkdownFilesMock.mockResolvedValueOnce(["/tmp/journal.md"]);
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.preview.continueAdding",
      }),
    );
    await user.click(
      await screen.findByRole("menuitem", {
        name: "firstContext.history.preview.addFiles",
      }),
    );

    await waitFor(() =>
      expect(appendMarkdownMock).toHaveBeenCalledWith("him-1", [
        "/tmp/journal.md",
      ]),
    );
    expect(await screen.findByText("journal.md")).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.preview.appendedWithDuplicates"),
    ).toBeInTheDocument();
    expect(deleteMock).not.toHaveBeenCalled();
  });

  it("can append another Markdown folder to the current preview", async () => {
    const user = userEvent.setup();
    pickDirectoryMock.mockResolvedValueOnce(["/tmp/more-notes"]);
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    await user.click(
      screen.getByRole("button", { name: "firstContext.history.picker.files" }),
    );
    await screen.findByTestId("history-import-preview");
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.preview.continueAdding",
      }),
    );
    await user.click(
      await screen.findByRole("menuitem", {
        name: "firstContext.history.preview.addFolder",
      }),
    );

    await waitFor(() =>
      expect(appendMarkdownMock).toHaveBeenCalledWith("him-1", [
        "/tmp/more-notes",
      ]),
    );
  });

  it("finishes an archive when only the user's messages have been queued", async () => {
    getMock.mockResolvedValue({
      ...conversationPreview(),
      status: "completed",
      quick_ready: true,
      self_participant_ids: ["user"],
      imported_count: 3,
      projection_target_count: 2,
      projected_count: 2,
      participants: [],
    });
    render(<HistoryImportFlow initialJobId="him-chatgpt" onJobUpdate={vi.fn()} />);
    await screen.findByText("firstContext.history.ready.completedChat");
    expect(screen.getByText("firstContext.history.ready.completedTitle")).toBeInTheDocument();
    expect(screen.queryByText("firstContext.history.ready.retry")).not.toBeInTheDocument();
    expect(translateMock).toHaveBeenCalledWith(
      "firstContext.history.ready.stages.source.saved",
      { saved: 3, total: 3 },
    );
    expect(translateMock).toHaveBeenCalledWith(
      "firstContext.history.ready.stages.memoryHandoff.sent",
      { queued: 2, total: 2 },
    );
  });

  it("shows and retries a completed import with a memory handoff gap", async () => {
    const user = userEvent.setup();
    const partialJob = {
      ...readyJob(),
      status: "completed" as const,
      projected_count: 0,
    };
    getMock.mockResolvedValue(partialJob);
    render(
      <HistoryImportFlow
        initialJobId="him-1"
        onJobUpdate={vi.fn()}
      />,
    );

    expect(await screen.findByTestId("history-import-ready")).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.ready.partial"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.ready.stages.source.saved"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.ready.stages.memoryHandoff.paused"),
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.ready.retry",
      }),
    );
    await waitFor(() => expect(resumeMock).toHaveBeenCalledWith("him-1"));
  });

  it("ignores an older source preview after the drawer closes and another source opens", async () => {
    const user = userEvent.setup();
    const firstPreview = deferred<{
      source_id: string;
      source_name: string;
      detected_kind: "document";
      records: HistoryImportJob["preview_records"];
      truncated: boolean;
    }>();
    const secondPreview = deferred<{
      source_id: string;
      source_name: string;
      detected_kind: "document";
      records: HistoryImportJob["preview_records"];
      truncated: boolean;
    }>();
    const secondSource = {
      ...documentPreview().sources[0],
      source_id: "second.md",
      source_name: "second.md",
    };
    previewMock.mockResolvedValue({
      ...documentPreview(),
      source_ids: ["notes.md", "second.md"],
      included_source_ids: ["notes.md", "second.md"],
      sources: [documentPreview().sources[0], secondSource],
    });
    getSourcePreviewMock.mockImplementation(
      (_jobId: string, sourceId: string) =>
        sourceId === "notes.md" ? firstPreview.promise : secondPreview.promise,
    );

    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
    await user.click(
      screen.getByRole("button", { name: "firstContext.history.picker.files" }),
    );
    const previewButtons = await screen.findAllByRole("button", {
      name: "firstContext.history.preview.previewFile",
    });
    await user.click(previewButtons[0]);
    const firstSignal = getSourcePreviewMock.mock.calls[0]?.[2] as AbortSignal;
    await user.click(
      screen.getByRole("button", { name: "firstContext.history.sourcePreview.close" }),
    );
    expect(firstSignal.aborted).toBe(true);

    await user.click(previewButtons[1]);
    secondPreview.resolve({
      source_id: "second.md",
      source_name: "second.md",
      detected_kind: "document",
      records: [{
        ...documentPreview().preview_records[0],
        source_id: "second.md",
        source_name: "second.md",
        content: "Second preview content",
      }],
      truncated: false,
    });
    expect(await screen.findByText("Second preview content")).toBeInTheDocument();

    firstPreview.resolve({
      source_id: "notes.md",
      source_name: "notes.md",
      detected_kind: "document",
      records: [{
        ...documentPreview().preview_records[0],
        content: "Stale first preview content",
      }],
      truncated: false,
    });
    await waitFor(() => {
      expect(screen.queryByText("Stale first preview content")).not.toBeInTheDocument();
    });
    expect(screen.getAllByText("second.md").length).toBeGreaterThan(0);
  });

  it("keeps choose-again locked until a selection update settles", async () => {
    const user = userEvent.setup();
    const selection = deferred<HistoryImportJob>();
    updateSelectionMock.mockReturnValue(selection.promise);
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    await user.click(
      screen.getByRole("button", { name: "firstContext.history.picker.files" }),
    );
    await user.click(
      await screen.findByRole("button", {
        name: "firstContext.history.preview.invertSelection",
      }),
    );
    const chooseAgainButton = screen.getByRole("button", {
      name: "firstContext.history.preview.chooseAgain",
    });
    expect(chooseAgainButton).toBeDisabled();
    expect(deleteMock).not.toHaveBeenCalled();

    selection.resolve({
      ...documentPreview(),
      included_source_ids: [],
      sources: documentPreview().sources.map((source) => ({
        ...source,
        included: false,
      })),
    });
    await waitFor(() => expect(chooseAgainButton).toBeEnabled());
    await user.click(chooseAgainButton);
    expect(deleteMock).toHaveBeenCalledWith("him-1", { previewOnly: true });
  });

  it("does not publish a preview job after the flow unmounts", async () => {
    const user = userEvent.setup();
    const preview = deferred<HistoryImportJob>();
    const onJobUpdate = vi.fn();
    previewMock.mockReturnValue(preview.promise);
    const { unmount } = render(
      <HistoryImportFlow onJobUpdate={onJobUpdate} />,
    );

    await user.click(
      screen.getByRole("button", { name: "firstContext.history.picker.files" }),
    );
    await waitFor(() => expect(previewMock).toHaveBeenCalled());
    unmount();
    preview.resolve(documentPreview());
    await Promise.resolve();
    await Promise.resolve();

    expect(onJobUpdate).not.toHaveBeenCalled();
  });

  it("shows a pre-quick failure and resumes it instead of confirming again", async () => {
    const user = userEvent.setup();
    const failedJob: HistoryImportJob = {
      ...documentPreview(),
      status: "failed",
      quick_ready: false,
      error_code: "history_importer_timeout",
    };
    getMock.mockResolvedValue(failedJob);
    resumeMock.mockResolvedValue({
      ...failedJob,
      status: "running",
    });

    render(
      <HistoryImportFlow initialJobId="him-1" onJobUpdate={vi.fn()} />,
    );

    expect(await screen.findByTestId("history-import-failed")).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.errors.history_importer_timeout"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.failed.errorCode"),
    ).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "firstContext.history.failed.retry" }),
    );
    expect(resumeMock).toHaveBeenCalledWith("him-1");
    expect(confirmMock).not.toHaveBeenCalled();
    expect(await screen.findByTestId("history-import-preparing")).toBeInTheDocument();
  });

  it("keeps a durable draft id when restoration fails and retries loading it", async () => {
    const user = userEvent.setup();
    getMock
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(documentPreview());
    const onJobUpdate = vi.fn();
    render(
      <HistoryImportFlow initialJobId="him-1" onJobUpdate={onJobUpdate} />,
    );

    expect(
      await screen.findByRole("button", {
        name: "firstContext.history.restoreRetry",
      }),
    ).toBeInTheDocument();
    expect(onJobUpdate).not.toHaveBeenCalledWith(null);
    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.restoreRetry",
      }),
    );
    expect(await screen.findByTestId("history-import-preview")).toBeInTheDocument();
    expect(getMock).toHaveBeenCalledTimes(2);
  });

  it("localizes picker and export-help failures and leaves the actions retryable", async () => {
    const user = userEvent.setup();
    pickMarkdownFilesMock.mockRejectedValueOnce(new Error("dialog unavailable"));
    pickDirectoryMock.mockRejectedValueOnce(new Error("dialog unavailable"));
    listImportersMock.mockResolvedValue([
      {
        plugin_id: "platform-history",
        connection_id: "archive-connection",
        importer_id: "account-export",
        display_name: "Platform history",
        display_name_i18n: {},
        description: "Import an account export.",
        description_i18n: {},
        month_timezone: null,
        accepted_extensions: ["zip"],
        participant_identity_scope: "export",
        export_help_url: "https://example.com/export",
      },
    ]);
    openExternalUrlMock.mockRejectedValueOnce(new Error("cannot open"));
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    const chooseFilesButton = screen.getByRole("button", {
      name: "firstContext.history.picker.files",
    });
    await user.click(chooseFilesButton);
    expect(
      await screen.findByText(
        "firstContext.history.errors.history_import_upload_failed",
      ),
    ).toBeInTheDocument();
    expect(chooseFilesButton).toBeEnabled();

    await user.click(
      screen.getByRole("button", {
        name: "firstContext.history.picker.folder",
      }),
    );
    expect(
      await screen.findByText(
        "firstContext.history.errors.history_import_upload_failed",
      ),
    ).toBeInTheDocument();

    await user.click(
      await screen.findByRole("button", {
        name: "firstContext.history.platform.help",
      }),
    );
    expect(
      await screen.findByText(
        "firstContext.history.errors.history_import_export_help_failed",
      ),
    ).toBeInTheDocument();
  });

  it("paginates large source selections and exposes separate import stages", async () => {
    const user = userEvent.setup();
    const sources = Array.from({ length: 51 }, (_, index) => ({
      ...documentPreview().sources[0],
      source_id: `note-${index}.md`,
      source_name: `note-${index}.md`,
    }));
    previewMock.mockResolvedValue({
      ...documentPreview(),
      source_ids: sources.map((source) => source.source_id),
      included_source_ids: sources.map((source) => source.source_id),
      sources,
    });
    render(<HistoryImportFlow onJobUpdate={vi.fn()} />);

    await user.click(
      screen.getByRole("button", { name: "firstContext.history.picker.files" }),
    );
    expect(await screen.findAllByRole("checkbox")).toHaveLength(50);
    expect(screen.getByText("note-0.md")).toBeInTheDocument();
    expect(screen.queryByText("note-50.md")).not.toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "firstContext.history.preview.nextPage" }),
    );
    expect(await screen.findByText("note-50.md")).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);

    getMock.mockResolvedValue({ ...readyJob(), job_id: "him-ready" });
    const { rerender } = render(
      <HistoryImportFlow initialJobId="him-ready" onJobUpdate={vi.fn()} />,
    );
    expect(
      await screen.findByText("firstContext.history.ready.stages.source.saved"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("firstContext.history.ready.stages.memoryHandoff.sending"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    rerender(<div />);
  });
it("previews the selected account when one package has two import connections", async () => {
  const user = userEvent.setup();
  listImportersMock.mockResolvedValue([
    ["personal", "Personal archive"], ["work", "Work archive"],
  ].map(([connectionId, name]) => ({
    plugin_id: "chatgpt-history", importer_id: "chatgpt_export", connection_id: connectionId,
    connection_display_name: name, display_name: "ChatGPT", display_name_i18n: {},
    month_timezone: null,
    description: "Import an export", description_i18n: {}, accepted_extensions: ["zip"],
    participant_identity_scope: "source", export_help_url: null,
  })));
  getRegistryMock.mockResolvedValue({ plugins: [] });
  pickHistoryImportFilesMock.mockResolvedValue(["/tmp/work-export.zip"]);
  previewImporterMock.mockResolvedValue(conversationPreview());
  render(<HistoryImportFlow onJobUpdate={vi.fn()} />);
  const label = await screen.findByText("Work archive");
  const row = label.closest('[data-connection-id="work"]') as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "firstContext.history.platform.choose" }));
  expect(previewImporterMock).toHaveBeenCalledWith({
    pluginId: "chatgpt-history", importerId: "chatgpt_export", connectionId: "work",
    resourceIds: ["/tmp/work-export.zip"],
  });
});

});
