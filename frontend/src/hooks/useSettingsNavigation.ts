import { type Dispatch, type SetStateAction, useCallback, useEffect, useMemo, useState } from 'react';
import { useChatShellStore } from '@/stores/chat-shell';
import { NAV_ITEMS, isNavGroup } from '@/constants/settings';

interface UseSettingsNavigationReturn {
  activeSection: string;
  setActiveSection: Dispatch<SetStateAction<string>>;
  expandedGroups: Record<string, boolean>;
  getGroupExpanded: (groupId: string) => boolean;
  setGroupExpanded: (groupId: string, expanded: boolean) => void;
  handleNavItemClick: (itemId: string, isGroup: boolean, firstChildId?: string) => void;
  usesInnerPaneScroll: boolean;
  timelineSelection: string | null;
  setTimelineSelection: Dispatch<SetStateAction<string | null>>;
  channelsSelection: string | null;
  setChannelsSelection: Dispatch<SetStateAction<string | null>>;
}

export function useSettingsNavigation(): UseSettingsNavigationReturn {
  const initialSearchParams = useMemo(() => new URLSearchParams(window.location.search), []);
  const settingsNavigationIntent = useChatShellStore((state) => state.settingsNavigationIntent);
  const [activeSection, setActiveSection] = useState(
    settingsNavigationIntent?.section || initialSearchParams.get('section') || 'appearance'
  );
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({
    preferences: true,
    llm: ['llmProviders', 'llmModels', 'speech', 'asr', 'tts'].includes(activeSection),
    companion: ['personalitySelection', 'personalitySettings', 'conversation', 'channels'].includes(activeSection),
    memory: ['memoryGeneral', 'memoryData', 'statisticsLlm'].includes(activeSection),
    plugins: ['pluginsInstalled', 'pluginsMarketplace'].includes(activeSection),
    timeline: false,
    memoryEngine: [
      'memoryRetrieval',
      'memoryWorkbench',
      'memoryEvents',
      'memoryKnowledge',
      'memoryReflection',
      'memorySkills',
    ].includes(activeSection),
    agentExtensions: ['toolsBuiltin', 'toolsPlugins', 'toolsSkills', 'mcpServers', 'codeAgent', 'hooks'].includes(activeSection),
    systemDiagnostics: ['statisticsRuntime', 'diagnostics'].includes(activeSection),
  });
  const [timelineSelection, setTimelineSelection] = useState<string | null>(
    settingsNavigationIntent?.source || initialSearchParams.get('source')
  );
  const [channelsSelection, setChannelsSelection] = useState<string | null>(null);

  useEffect(() => {
    if (!settingsNavigationIntent) return;
    const { section, source } = settingsNavigationIntent;
    if (section) {
      setActiveSection(section);
      const group = NAV_ITEMS.find((item) => isNavGroup(item) && item.children.some((child) => child.id === section));
      if (group) setExpandedGroups((previous) => ({ ...previous, [group.id]: true }));
    }
    setTimelineSelection(source ?? null);
  }, [settingsNavigationIntent]);

  const usesInnerPaneScroll = useMemo(
    () => activeSection === 'llmProviders' || activeSection === 'toolsSkills',
    [activeSection]
  );

  const getGroupExpanded = useCallback(
    (groupId: string) => expandedGroups[groupId] ?? false,
    [expandedGroups]
  );

  const setGroupExpanded = useCallback((groupId: string, expanded: boolean) => {
    setExpandedGroups((prev) => ({ ...prev, [groupId]: expanded }));
  }, []);

  const handleNavItemClick = useCallback(
    (itemId: string, isGroup: boolean, firstChildId?: string) => {
      if (isGroup) {
        const isExpanded = getGroupExpanded(itemId);
        if (isExpanded) {
          setGroupExpanded(itemId, false);
          return;
        }
        setGroupExpanded(itemId, true);
        setActiveSection(firstChildId || itemId);
        return;
      }
      setActiveSection(itemId);
      if (itemId === 'timeline') {
        setTimelineSelection(null);
      }
      if (itemId === 'channels') {
        setChannelsSelection(null);
      }
    },
    [getGroupExpanded, setGroupExpanded]
  );

  return {
    activeSection,
    setActiveSection,
    expandedGroups,
    getGroupExpanded,
    setGroupExpanded,
    handleNavItemClick,
    usesInnerPaneScroll,
    timelineSelection,
    setTimelineSelection,
    channelsSelection,
    setChannelsSelection,
  };
}

export type { UseSettingsNavigationReturn };
