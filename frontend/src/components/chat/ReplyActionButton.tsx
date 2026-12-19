import { useTranslation } from 'react-i18next';
import { transcriptActionClass } from './chat-styles';

type ReplyActionButtonProps = {
  onClick: (event: React.MouseEvent<HTMLButtonElement>) => void;
};

export const ReplyActionButton = ({ onClick }: ReplyActionButtonProps) => {
  const { t } = useTranslation();

  return (
    <button
      type="button"
      aria-label={t('chat.reply.action')}
      title={t('chat.reply.action')}
      onClick={onClick}
      className={transcriptActionClass}
    >
      {t('chat.reply.action')}
    </button>
  );
};