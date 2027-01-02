import { useCallback, useState } from 'react';
import type { EndpointRef } from '@/api/modules/channelEndpoints';
import type { RecordSelection } from '@/domain/chat/record-selection';
import type { FixedReasoning } from '@/domain/chat/reasoning';
import type { ChatDraftOwner } from '@/runtime/chat-draft-storage';

type Options = {
  owner: ChatDraftOwner;
  deliveryTargets: EndpointRef[] | null;
  selection: RecordSelection | null;
  fixed: FixedReasoning | null;
};

const emptyOptions = (owner: ChatDraftOwner): Options => ({
  owner, deliveryTargets: null, selection: null, fixed: null,
});

/** Bind optional reasoning, private records and extra recipients to one active draft. */
export function useChatTurnOptions(owner: ChatDraftOwner) {
  const [stored, setStored] = useState(() => emptyOptions(owner));
  if (stored.owner !== owner) setStored(emptyOptions(owner));

  const setFixedReasoning = useCallback((fixed: FixedReasoning | null) => {
    setStored(current => current.owner === owner && current.fixed !== fixed ? { ...current, fixed } : current);
  }, [owner]);
  const consumeFixedReasoning = useCallback((fixed: FixedReasoning) => {
    setStored(current => current.owner === owner && current.fixed === fixed ? { ...current, fixed: null } : current);
  }, [owner]);
  const setDeliveryTargets = useCallback((deliveryTargets: EndpointRef[] | null) => {
    setStored(current => current.owner === owner && !current.selection ? { ...current, deliveryTargets } : current);
  }, [owner]);
  const setRecordSelection = useCallback((selection: RecordSelection | null) => {
    setStored(current => current.owner === owner && !current.deliveryTargets?.length
      ? { ...current, selection } : current);
  }, [owner]);
  const consumeSelection = useCallback((selection: RecordSelection) => {
    setStored(current => current.owner === owner && current.selection === selection
      ? { ...current, selection: null } : current);
  }, [owner]);
  const clearTurnOptions = useCallback(() => {
    setStored(current => current.owner === owner ? emptyOptions(owner) : current);
  }, [owner]);
  return { deliveryTargets: stored.deliveryTargets, selectedRecords: stored.selection,
    selectedReasoning: stored.fixed, setFixedReasoning, consumeFixedReasoning,
    setDeliveryTargets, setRecordSelection, consumeSelection, clearTurnOptions };
}
