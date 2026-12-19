import { useEffect } from 'react';
import { FileText, ImagePlus, Paperclip } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';

type ComposerAttachmentMenuProps = {
  isOpen: boolean;
  coreModelSupportsVision: boolean;
  onOpenChange: (open: boolean) => void;
  onPickImage: () => void;
  onPickFile: () => void;
  disabled?: boolean;
};

export const ComposerAttachmentMenu = ({
  isOpen,
  coreModelSupportsVision,
  onOpenChange,
  onPickImage,
  onPickFile,
  disabled = false,
}: ComposerAttachmentMenuProps) => {
  const { t } = useTranslation();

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
          className="size-8 rounded-lg text-muted-foreground"
        >
          <Paperclip className="size-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" side="top" sideOffset={8} collisionPadding={8} className="min-w-44">
        <DropdownMenuItem onSelect={onPickImage} disabled={!coreModelSupportsVision}>
          <ImagePlus className="size-4" />
          {t('chat.attachments.addImage')}
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={onPickFile}>
          <FileText className="size-4" />
          {t('chat.attachments.addFile')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
};
