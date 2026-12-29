import { z } from 'zod';
import { api, unwrapGatewayPayload } from '../client';

const result = z.object({ kept: z.boolean() }).strict();

export async function chatKeep(sessionId: string, messageId: string, keep?: boolean, signal?: AbortSignal) {
  const body = {session_id: sessionId, message_id: messageId, ...(keep === undefined ? {} : {keep})};
  const response = await api.post(keep === undefined ? '/timeline/keeps/read' : '/timeline/keeps', body, {signal});
  const {kept} = result.parse(unwrapGatewayPayload(response));
  if (keep !== undefined && kept !== keep) throw new Error('Unexpected timeline keep receipt');
  return kept;
}
