/**
 * Settings page constants.
 */

import {
  Activity,
  Brain,
  Cpu,
  Database,
  HeartHandshake,
  PlugZap,
  ScrollText,
  Settings2,
  ShieldCheck,
  Wrench,
} from 'lucide-react';

import type { NavItem } from '@/types/settings';
export { isNavGroup } from '@/types/settings';

// ============================================================================
// Storage Keys
// ============================================================================

export const LANGUAGE_STORAGE_KEY = 'magi_language';

// ============================================================================
// Navigation Items
// ============================================================================

export const NAV_ITEMS: NavItem[] = [
  {
    id: 'preferences',
    icon: Settings2,
    children: [
      { id: 'appearance' },
      { id: 'desktop' },
      { id: 'network' },
      { id: 'connections' },
      { id: 'about' },
    ],
  },
  {
    id: 'llm',
    icon: Brain,
    children: [
      { id: 'llmProviders' },
      { id: 'llmModels' },
      { id: 'speech' },
    ],
  },
  {
    id: 'companion',
    icon: HeartHandshake,
    children: [
      { id: 'personalitySelection' },
      { id: 'personalitySettings' },
      { id: 'conversation' },
      { id: 'channels' },
    ],
  },
  {
    id: 'memory',
    icon: Database,
    children: [
      { id: 'memoryGeneral' },
      { id: 'memoryData' },
      { id: 'statisticsLlm' },
    ],
  },
  { id: 'privacy', icon: ShieldCheck },
  {
    id: 'plugins',
    icon: PlugZap,
    children: [
      { id: 'pluginsInstalled' },
      { id: 'pluginsMarketplace' },
    ],
  },
  { id: 'timeline', icon: ScrollText },
  {
    id: 'memoryEngine',
    icon: Cpu,
    developerOnly: true,
    children: [
      { id: 'memoryRetrieval' },
      { id: 'memoryWorkbench' },
      { id: 'memoryEvents' },
      { id: 'memoryKnowledge' },
      { id: 'memoryReflection' },
      { id: 'memorySkills' },
    ],
  },
  {
    id: 'agentExtensions',
    icon: Wrench,
    developerOnly: true,
    children: [
      { id: 'toolsBuiltin' },
      { id: 'toolsPlugins' },
      { id: 'toolsSkills' },
      { id: 'mcpServers' },
      { id: 'codeAgent' },
      { id: 'hooks' },
    ],
  },
  {
    id: 'systemDiagnostics',
    icon: Activity,
    developerOnly: true,
    children: [
      { id: 'statisticsRuntime' },
      { id: 'diagnostics' },
    ],
  },
];

export const DEVELOPER_SETTINGS_SECTION_IDS: ReadonlySet<string> = new Set(
  NAV_ITEMS.filter((item) => item.developerOnly).flatMap((item) =>
    Array.isArray(item.children) ? [item.id, ...item.children.map((child) => child.id)] : [item.id]
  ),
);
