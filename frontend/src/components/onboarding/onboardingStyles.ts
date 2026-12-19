export const ONBOARDING_PRIMARY_ACTION_CLASS =
  'h-11 rounded-lg bg-primary px-5 text-sm font-medium text-primary-foreground shadow-[0_1px_2px_hsl(var(--shadow-color)/0.08)] transition-[background-color,color,box-shadow,transform] duration-200 hover:bg-[hsl(var(--primary)/0.92)] active:translate-y-px active:shadow-none focus-visible:ring-primary/20 disabled:bg-muted disabled:text-muted-foreground disabled:opacity-100 disabled:shadow-none';

export const ONBOARDING_SECONDARY_ACTION_CLASS =
  'h-11 rounded-lg px-4 text-sm font-medium text-muted-foreground shadow-none transition-[background-color,color,transform] duration-200 hover:bg-muted/70 hover:text-foreground active:translate-y-px active:bg-muted focus-visible:ring-foreground/15 disabled:opacity-40';

export const ONBOARDING_FIELD_CLASS =
  'rounded-md border-0 focus-visible:ring-primary/20 focus-visible:ring-offset-0 bg-card text-foreground shadow-[inset_0_0_0_1px_hsl(var(--border)/0.72),0_1px_2px_hsl(var(--shadow-color)/0.035)] outline-hidden transition-[background-color,box-shadow] duration-200 placeholder:text-muted-foreground/60 hover:shadow-[inset_0_0_0_1px_hsl(var(--border)/0.95),0_1px_2px_hsl(var(--shadow-color)/0.05)] focus:bg-card focus:ring-2 focus:ring-primary/20 focus:shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.28)] motion-reduce:transition-none';

// 嵌入暖色内容区时的字段样式:和背景相近的 muted 底,而不是纯白卡片。
export const ONBOARDING_FIELD_MUTED_CLASS =
  'rounded-md border-0 focus-visible:ring-primary/20 focus-visible:ring-offset-0 bg-muted/45 text-foreground shadow-[inset_0_0_0_1px_hsl(var(--border)/0.55)] outline-hidden transition-[background-color,box-shadow] duration-200 placeholder:text-muted-foreground/60 hover:bg-muted/55 focus:bg-muted/55 focus:ring-2 focus:ring-primary/20 motion-reduce:transition-none';

// 选中态:中性纸面 + 低调的 primary 细描边,不用彩色填充(去「AI 应用」的粉色 surface)。
export const ONBOARDING_SELECTED_SURFACE_CLASS =
  'bg-card shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.38)]';
export const ONBOARDING_TITLE_CLASS =
  'font-editorial text-[1.9rem] font-bold leading-snug text-foreground outline-hidden';

export const ONBOARDING_DESCRIPTION_CLASS =
  'mt-3 max-w-3xl text-sm leading-6 text-muted-foreground';
