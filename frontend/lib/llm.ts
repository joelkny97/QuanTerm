/** Assistant payloads (see services/api/llm.py). */

export interface LlmSource {
  kind: string | null;
  score: number | null;
  title: string;
  source: string | null;
  url: string | null;
  published_at: string | null;
}

export interface LlmToolCall { tool: string; input: unknown }

export interface ChatResponse {
  answer: string;
  sources: LlmSource[];
  tool_calls: LlmToolCall[];
  model: string;
}

export interface LlmStatus {
  provider: string;
  embed_provider: string;
  base_url: string;
  chat_model: string;
  embed_model: string;
  embed_dim: number;
  authenticated: boolean;
  reachable: boolean;
  models: string[];
  chat_ready: boolean;
  embed_ready: boolean;
  vectors: number;
  error?: string;
}

export interface ChatTurn {
  role: 'user' | 'assistant';
  content: string;
  sources?: LlmSource[];
  toolCalls?: LlmToolCall[];
}
