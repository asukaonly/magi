import { useCallback, useState } from 'react';
import type { EndpointRef } from '@/api/modules/channelEndpoints';
import type { RecordSelection } from '@/domain/chat/record-selection';
import type { ChatDraftOwner } from '@/runtime/chat-draft-storage';

type Options = {
  owner: ChatDraftOwner;
  deliveryTargets: EndpointRef[] | null;
  selection: RecordSelection | null;
};

const emptyOptions = (owner: ChatDraftOwner): Options => ({ owner, deliveryTargets: null, selection: null });

/** One active draft can specify private records or extra recipients. Neither is a session default. */
export function useChatTurnOptions(owner: ChatDraftOwner) {
  const [stored, setStored] = useState(() => emptyOptions(owner));
  if (stored.owner !== owner) setStored(emptyOptions(owner));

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
    setDeliveryTargets, setRecordSelection, consumeSelection, clearTurnOptions };
}
