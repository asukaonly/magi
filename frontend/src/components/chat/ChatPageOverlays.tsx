import { useTranslation } from 'react-i18next';
import type { NormalizedExecutionTraceSnapshot } from '@/domain/chat/state';
import { HistoryImagePreviewDialog } from './HistoryImagePreviewDialog';
import ToolchainDrawer from './ToolchainDrawer';

type HistoryImagePreview = {
  name: string;
  url: string;
};

type ChatPageOverlaysProps = {
  drawerOpen: boolean;
  historyImagePreview: HistoryImagePreview | null;
  loadingTrace: boolean;
  onCloseHistoryImagePreview: () => void;
  onCloseTraceDrawer: () => void;
  traceSnapshot: NormalizedExecutionTraceSnapshot | null;
  traceFailed: boolean;
};

export const ChatPageOverlays = ({
  drawerOpen,
  historyImagePreview,
  loadingTrace,
  onCloseHistoryImagePreview,
  onCloseTraceDrawer,
  traceSnapshot,
  traceFailed,
}: ChatPageOverlaysProps) => {
  const { t } = useTranslation('app');

  return (
    <>
      <ToolchainDrawer
        open={drawerOpen}
        onOpenChange={(open) => !open && onCloseTraceDrawer()}
        loading={loadingTrace}
        failed={traceFailed}
        snapshot={traceSnapshot}
        title={t('chat.trace.title')}
        subtitle={t('chat.trace.subtitle')}
      />
      <HistoryImagePreviewDialog
        preview={historyImagePreview}
        onClose={onCloseHistoryImagePreview}
      />
    </>
  );
};