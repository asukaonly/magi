import { useEffect, useRef } from 'react';
import { BookOpenCheck, FileText, ImagePlus, Plus } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

export type ComposerAttachmentRecordAction = {
  label: string;
  disabled?: boolean;
  title?: string;
  onSelect: () => void;
};

type ComposerAttachmentMenuProps = {
  isOpen: boolean;
  coreModelSupportsVision: boolean;
  onOpenChange: (open: boolean) => void;
  onPickImage: () => void;
  onPickFile: () => void;
  recordAction?: ComposerAttachmentRecordAction;
  disabled?: boolean;
};

export const ComposerAttachmentMenu = ({
  isOpen,
  coreModelSupportsVision,
  onOpenChange,
  onPickImage,
  onPickFile,
  recordAction,
  disabled = false,
}: ComposerAttachmentMenuProps) => {
  const { t } = useTranslation();
  const suppressCloseAutoFocusRef = useRef(false);

  useEffect(() => {
    if (disabled && isOpen) onOpenChange(false);
  }, [disabled, isOpen, onOpenChange]);

  return (
    <DropdownMenu modal={false} open={isOpen && !disabled} onOpenChange={onOpenChange}>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          disabled={disabled}
          aria-label={t('chat.attachments.add')}
          title={t('chat.attachments.add')}
          className="size-8 rounded-lg text-muted-foreground hover:bg-muted/45 hover:text-foreground"
        >
          <Plus className="size-4" strokeWidth={1.75} />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        side="top"
        sideOffset={8}
        collisionPadding={8}
        onCloseAutoFocus={(event) => {
          if (suppressCloseAutoFocusRef.current) {
            suppressCloseAutoFocusRef.current = false;
            event.preventDefault();
          }
        }}
        className="min-w-44 rounded-xl border-border/75 bg-card p-1.5 text-card-foreground shadow-[0_14px_36px_hsl(var(--shadow-color)/0.14)] dark:shadow-[0_18px_48px_hsl(var(--shadow-color)/0.5)]"
      >
        <DropdownMenuItem onSelect={onPickImage} disabled={!coreModelSupportsVision} className="rounded-lg px-2.5 py-1.5">
          <ImagePlus className="size-4" />
          {t('chat.attachments.addImage')}
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={onPickFile} className="rounded-lg px-2.5 py-1.5">
          <FileText className="size-4" />
          {t('chat.attachments.addFile')}
        </DropdownMenuItem>
        {recordAction ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              disabled={recordAction.disabled}
              title={recordAction.title}
              className="rounded-lg px-2.5 py-1.5"
              onSelect={() => {
                suppressCloseAutoFocusRef.current = true;
                recordAction.onSelect();
              }}
            >
              <BookOpenCheck className="size-4" />
              {recordAction.label}
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
};
