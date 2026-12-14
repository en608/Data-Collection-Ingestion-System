export interface Config {
  knowledge_space?: { id: string; name: string }
  binding_error?: string | null
  binding?: { status: 'unconfigured' | 'unbound' | 'bound' | 'conflict'; verified_at: string | null }
  mode?: 'demo' | 'live'
  capabilities: { search: boolean; crawl: boolean; knowledge: boolean; llm: boolean }
  missing_config: string[]
  worker: { online: boolean; last_seen: string | null }
  counts: { materials: number; documents: number; ready: number }
  limits: { max_results: number }
  version: string
}

export interface Job {
  step_summary?: { total: number; completed: number; failed: number; retryable: boolean }
  id: string
  kind: string
  status: string
  progress: number
  stage: string
  message: string
  error: string | null
  created_at: string
  updated_at: string
  payload: Record<string, unknown>
}

export interface Material {
  id: string
  job_id: string
  title: string
  url: string
  source_domain: string
  published_at: string | null
  summary: string
  relevance_reason: string
  content_type: string
  word_count: number
  quality_status: string
  quality_notes: string[]
  content_hash: string
  document_id: string | null
  document_status?: string | null
  can_reselect?: boolean
  topic_ids: string[]
  detected_language: string
  parser_id: string
  file_name: string | null
  file_mime: string | null
  file_size: number | null
  extraction_status: string
  filter_results: Record<string, unknown>
  has_file: boolean
}

export interface Document {
  version_id?: string | null
  id: string
  material_id: string
  title: string
  url: string
  content_type: string
  status: 'queued' | 'importing' | 'indexing' | 'review' | 'ready' | 'failed' | 'uncertain' | 'deleting' | 'delete_failed' | 'deleted'
  error: string | null
  chunk_policy: string
  chunk_count: number | null
  created_at: string
  updated_at: string
  topic_ids: string[]
  parser_id: string
  detected_language: string
  has_file?: boolean
  file_name?: string | null
  file_mime?: string | null
  file_size?: number | null
  validation_result?: Record<string, unknown>
  quality_notes?: string[]
}

export interface Topic { id: string; name: string; parent_id: string | null; aliases: string[] }
export type ChatScope = 'all' | 'topics' | 'documents'
export interface ChatInput { conversation_id: string | null; question: string; scope?: ChatScope; topic_ids?: string[]; document_ids?: string[] }

export interface Source {
  version_id?: string | null
  segment_id?: string | null
  excerpt_sha256?: string
  availability?: 'current' | 'withdrawn' | 'unverified'
  id: string
  title: string
  url: string
  excerpt: string
  document_id: string
  score: number
  available?: boolean
}

export interface Conversation { id: string; title: string; created_at: string; updated_at: string }
export interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  sources: Source[]
  created_at: string
  answer_status?: 'answered' | 'partial' | 'insufficient' | 'invalid_citations' | 'no_evidence' | 'withdrawn' | 'error' | null
}
export interface CollectionInput { topic: string; count: number; language: string; purpose: string; time_range: string; material_type: string; topic_ids: string[] }
export interface StreamEvent { event: string; data: Record<string, unknown> }
