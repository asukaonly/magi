import { useEffect, useState } from 'react';
import { UserRound } from 'lucide-react';
import { getRuntimeConfig } from '@/runtime/config';
import { cn } from '@/lib/utils';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { reportStartupMilestone } from '@/runtime/startup-diagnostics';

export type ChatAvatarState = 'idle' | 'streaming' | 'failed' | 'static';

type ChatRoleAvatarProps = {
  role: 'user' | 'assistant';
  assistantName: string;
  assistantAvatar: string;
  /**
   * Lifecycle hint for the assistant avatar. `'static'` (or absent) renders
   * historical or non-active turns without any animation. `'idle'` shows a
   * slow breathing pulse to signal "the AI is here". `'streaming'` is a
   * faster pulse that reads as "actively thinking". `'failed'` paints a red
   * static halo. User avatars ignore this prop.
   */
  avatarState?: ChatAvatarState;
  size?: 'sm' | 'md';
};

const resolveAvatarSrc = (assistantAvatar: string): string => {
  if (!assistantAvatar) {
    return '';
  }
  if (assistantAvatar.startsWith('/')) {
    const apiBaseUrl = getRuntimeConfig().apiBaseUrl;
    const baseUrl = apiBaseUrl.replace(/\/api\/?$/, '');
    return `${baseUrl}${assistantAvatar}`;
  }
  return assistantAvatar;
};

const canRenderImage = (src: string): boolean =>
  src.startsWith('http://') || src.startsWith('https://') || src.startsWith('data:image/');

export const ChatRoleAvatar = ({
  role,
  assistantName,
  assistantAvatar,
  avatarState = 'static',
  size = 'md',
}: ChatRoleAvatarProps) => {
  const avatarSrc = resolveAvatarSrc(assistantAvatar);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const dimensionClass = size === 'sm' ? 'h-7 w-7 text-xs' : 'h-9 w-9 text-sm';

  useEffect(() => {
    setAvatarFailed(false);
  }, [avatarSrc]);

  if (role === 'user') {
    return (
      <div className={cn('flex shrink-0 items-center justify-center rounded-full border border-border/55 bg-card text-muted-foreground shadow-xs', dimensionClass)}>
        <UserRound className={size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4'} />
      </div>
    );
  }

  const initial = assistantName?.trim().charAt(0)?.toUpperCase() || 'A';

  // Only the lifecycle states emit a `data-avatar-state` attribute. Static
  // (historical) avatars render without any animation hook so they don't
  // distract from the active turn.
  const animatedState = avatarState === 'static' ? undefined : avatarState;

  const content = avatarSrc && canRenderImage(avatarSrc) && !avatarFailed ? (
    <div className={cn('flex shrink-0 items-center justify-center overflow-hidden rounded-full', dimensionClass)}>
      <ProtectedImage
        src={avatarSrc}
        alt={assistantName}
        eager
        onLoad={() => reportStartupMilestone('chat.avatar_loaded')}
        className="h-full w-full object-cover"
        onError={() => setAvatarFailed(true)}
        onProtectedAccessError={() => setAvatarFailed(true)}
      />
    </div>
  ) : (
    <div className={cn('flex shrink-0 items-center justify-center rounded-full bg-primary font-medium text-primary-foreground', dimensionClass)}>
      {initial}
    </div>
  );

  return (
    <span
      className={cn('chat-avatar-shell shrink-0 self-start', dimensionClass, size === 'sm' && 'mt-0.5')}
      data-avatar-state={animatedState}
      aria-hidden="true"
    >
      {content}
    </span>
  );
};
