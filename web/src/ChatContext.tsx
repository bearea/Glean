import { createContext } from 'react';
import type { KnowledgeSource } from './KnowledgeSources';
export type ChatEnvironment = {
  ownerId: string;
  drafts: Map<string, string>;
  microphoneBusy: boolean;
  onOpenRecording?: (source: KnowledgeSource) => Promise<void>;
};
export const ChatContext = createContext<ChatEnvironment>({
  ownerId: '',
  drafts: new Map(),
  microphoneBusy: false,
});
