export type Card =
  | { type: "table"; label: string; title: string; columns: string[]; rows: Record<string, unknown>[]; total: number;
      link?: string | null; empty?: string }
  | { type: "record"; label: string; title: string; fields: Record<string, unknown>; link?: string | null }
  | { type: "metric"; label: string; title: string; metrics: Record<string, unknown>; link?: string | null }
  | DraftCard;

export interface DraftCard {
  type: "draft";
  label: string;
  draft_id: string;
  action_type: string;
  title: string;
  summary: string;
  preview: Record<string, unknown>;
  params: Record<string, unknown>;
  status: string;
  expires_at: string;
  actions: string[];
  result?: Record<string, unknown> | null;
  error?: string | null;
  link?: string | null;
  superseded_by?: string | null;
}

export interface Message {
  id: string;
  role: "user" | "assistant" | string;
  content: string;
  cards: Card[];
  agents: string[];
  status: string;
  created_at: string;
}

export interface ChatOut {
  conversation_id: string;
  message: Message;
  agents: string[];
  status: string;
  provider: string;
}

export interface Conversation {
  id: string;
  title: string;
  updated_at: string;
  messages?: Message[];
}
