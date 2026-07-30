export type WikiSection = {
  id?: number;
  paper_id?: number;
  section: string;
  title: string;
  content: string;
  updated_at?: string;
};

export type User = {
  id: number;
  username: string;
};

export type Concept = {
  id: number;
  name: string;
  description: string;
  relation: string;
  weight: number;
};

export type Note = {
  id: number;
  paper_id: number;
  note: string;
  comment?: string;
  created_at: string;
  updated_at?: string;
};

export type PaperPdf = {
  available: boolean;
  cached: boolean;
  source_available: boolean;
  view_url: string | null;
  download_url: string | null;
};

export type PaperPreparation = {
  status: "not_queued" | "queued" | "download" | "parse" | "index" | "retry_wait" | "ready" | "failed";
  attempt_count: number;
  max_attempts: number;
  error_code?: string | null;
  error_message?: string | null;
  updated_at?: string | null;
};

export type PaperL1Overview = {
  paper_id?: number;
  source_hash?: string | null;
  overview?: string | null;
  status: "not_ready" | "queued" | "running" | "completed" | "failed";
  attempt_count?: number;
  max_attempts?: number;
  error_code?: string | null;
  error_message?: string | null;
  created_at?: string;
  updated_at?: string;
  completed_at?: string | null;
};

export type PaperUpload = {
  visibility: "private" | "public";
  provenance: "user_upload" | "legacy_upload";
  moderation_status: "unreviewed" | "approved" | "rejected";
  owned_by_current_user: boolean;
  original_filename?: string | null;
};

export type PaperSectionStructure = {
  status: "structured" | "page_fallback" | "not_ready";
  section_count: number;
  page_section_count: number;
};

export type Paper = {
  id: number;
  source?: "arxiv" | "usenix" | "sigops" | "upload" | string;
  source_id: string;
  source_url?: string;
  venue?: string;
  pdf: PaperPdf;
  preparation: PaperPreparation;
  title: string;
  authors: string[];
  abstract: string;
  categories: string[];
  primary_category: string;
  published_at: string;
  updated_at?: string;
  processing_status: "pending" | "processed" | "failed";
  section_structure?: PaperSectionStructure;
  is_favorite: boolean;
  upload?: PaperUpload | null;
  created_at?: string;
  wiki?: WikiSection[];
  concepts?: Concept[];
  notes?: Note[];
  document?: PaperDocument | null;
  paper_l1?: PaperL1Overview | null;
  summaries?: PaperSummary[];
};

export type PaperDocument = {
  parser_name: string;
  parser_version?: string;
  source_hash?: string;
  content_markdown: string;
  token_count: number;
  status: "pending" | "processing" | "completed" | "failed";
  error?: string;
  parsed_at?: string;
  updated_at?: string;
};

export type PaperSection = {
  paper_id: number;
  section_id: string;
  title: string;
  content: string;
};

export type PaperIndexEvidence = {
  entry_id: string;
  topic: string;
  paper_id: number;
  source_hash: string;
  section_id: string;
  quote: string;
  quote_start: number;
  quote_end: number;
  quote_hash: string;
};

export type PaperContextIndex = {
  paper_id: number;
  spec_version?: number;
  source_hash?: string;
  status: "completed" | "stale" | "failed" | "not_ready";
  error?: string | null;
  raw_markdown?: string;
  index_markdown?: string;
  header?: Record<string, string>;
  evidence?: PaperIndexEvidence[];
  evidence_count?: number;
  content_hash?: string;
  created_at?: string;
  updated_at?: string;
};

export type WorkspacePaperIndexStatus = {
  workspace_id: string;
  paper_id: number;
  paper_title?: string;
  source_hash?: string | null;
  paper_index_content_hash?: string | null;
  status: "completed" | "stale" | "failed";
  error?: string | null;
  created_at?: string;
  updated_at?: string;
};

export type WorkspaceContextIndex = {
  workspace_id: string;
  workspace_title?: string;
  spec_version?: number;
  workspace_fingerprint?: string;
  status: "completed" | "stale" | "failed" | "not_ready";
  error?: string | null;
  index_markdown?: string;
  content_hash?: string;
  paper_count: number;
  paper_indexes: WorkspacePaperIndexStatus[];
  created_at?: string;
  updated_at?: string;
};

export type WorkspaceBuildJobStatus =
  | "not_ready"
  | "queued"
  | "running"
  | "retry_wait"
  | "completed"
  | "failed";

export type WorkspaceBuildPhase =
  | "spec"
  | "paper_indexes"
  | "render"
  | "completed";

export type WorkspaceHeaderMode = "default" | "auto" | "custom";

export type WorkspaceHeaderField = {
  key?: string;
  label: string;
  description: string;
};

export type WorkspacePaperIndexTask = {
  id: string;
  job_id: string;
  workspace_id: string;
  paper_id: number;
  paper_title?: string;
  source_hash?: string | null;
  status: "queued" | "running" | "completed" | "failed";
  attempt_count: number;
  max_attempts: number;
  error?: string | null;
  created_at?: string;
  updated_at?: string;
  completed_at?: string | null;
};

export type WorkspaceBuildJob = {
  id?: string;
  workspace_id: string;
  status: WorkspaceBuildJobStatus;
  phase?: WorkspaceBuildPhase;
  header_mode?: WorkspaceHeaderMode;
  header_spec?: { fields: WorkspaceHeaderField[] };
  header_spec_version?: number;
  attempt_count?: number;
  max_attempts?: number;
  error_code?: string | null;
  error_message?: string | null;
  tasks?: WorkspacePaperIndexTask[];
  created_at?: string;
  updated_at?: string;
  started_at?: string | null;
  completed_at?: string | null;
};

export type PaperSummary = {
  id: number;
  paper_id?: number;
  content: string;
  model: string;
  prompt_version: string;
  source_hash?: string;
  is_active: boolean | number;
  created_at: string;
};

export type Workspace = {
  id: string;
  owner_user_id: number;
  title: string;
  description: string;
  project_id?: string | null;
  folder_id?: number | null;
  project_title?: string | null;
  folder_name?: string | null;
  created_at: string;
  updated_at: string;
};

export type ChatThread = {
  id: string;
  paper_id: number | null;
  workspace_id?: string | null;
  title: string;
  active_leaf_id?: string;
  message_token_limit: number;
  archived: boolean | number;
  created_at: string;
  updated_at: string;
};

export type ChatMessageRow = {
  id: string;
  parent_id?: string;
  source_message_id?: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  content_parts: ChatContentPart[];
  status: "running" | "complete" | "failed";
  created_at: string;
};

export type ChatTextPart = { type: "text"; text: string };
export type ChatJsonValue = string | number | boolean | null | readonly ChatJsonValue[] | { readonly [key: string]: ChatJsonValue };
export type ChatToolCallPart = {
  type: "tool-call";
  toolCallId: string;
  toolName: string;
  args: { readonly [key: string]: ChatJsonValue };
  argsText: string;
  result?: unknown;
  isError?: boolean;
  durationMs?: number;
};
export type ChatContentPart = ChatTextPart | ChatToolCallPart;

export type ChatMessageRepository = {
  headId?: string;
  messages: ChatMessageRow[];
};

export type ResearchProjectStatus = "active" | "archived";
export type ResearchProjectItemType = "run" | "paper" | "research_report";
export type ProjectDependencyStatus = "current" | "stale" | "inaccessible";

export type ResearchProject = {
  id: string;
  owner_user_id: number;
  title: string;
  description: string;
  status: ResearchProjectStatus;
  item_count?: number;
  current_item_count?: number;
  stale_item_count?: number;
  inaccessible_item_count?: number;
  created_at: string;
  updated_at: string;
};

export type ResearchProjectItem = {
  id: string;
  project_id: string;
  item_type: ResearchProjectItemType;
  run_id?: string | null;
  paper_id?: number | null;
  artifact_id?: string | null;
  artifact_version?: number | null;
  source_run_id?: string | null;
  source_hash_snapshot?: string | null;
  position: number;
  dependency_status: ProjectDependencyStatus;
  title?: string | null;
  subtitle?: string | null;
  added_at: string;
  updated_at: string;
};

export type ResearchProjectItemInput =
  | { item_type: "run"; run_id: string }
  | { item_type: "paper"; paper_id: number }
  | { item_type: "research_report"; artifact_id: string; artifact_version: number };

export type ResearchProjectBatchAddResult = {
  added_paper_ids: number[];
  existing_paper_ids: number[];
  failed: Array<{ paper_id: number; reason: "paper_not_found" | string }>;
};

export type ResearchProjectBacklink = {
  project_id: string;
  project_title: string;
  project_status: ResearchProjectStatus;
  item_id: string;
};

export type ResearchReportLibraryItem = {
  artifact_id: string;
  artifact_version: number;
  run_id: string;
  run_title: string;
  title: string;
  topic: string;
  status: "completed" | "stale" | "inaccessible";
  is_current: boolean;
  created_at: string;
  updated_at: string;
};

export type Stats = {
  papers: number;
  processed: number;
  favorites: number;
  concepts: number;
  notes: number;
  categories: Array<{ category: string; count: number }>;
};

export type IngestResult = {
  count: number;
  fetched_count: number;
  duplicate_count: number;
  paper_ids: number[];
  queued_count: number;
  active_count: number;
  ready_count: number;
};

export type PaperProcessingEnqueueResult = {
  disposition: "queued" | "active" | "ready" | "failed";
  preparation: PaperPreparation;
};

export type Subscription = {
  id: number;
  topic: string;
  created_at: string;
};

export type WikiSearchResult = {
  id: number;
  paper_id: number;
  paper_title: string;
  source: string;
  source_id: string;
  source_url?: string;
  primary_category: string;
  section: string;
  section_title: string;
  content: string;
  score: number;
  evidence_id?: string;
  paper_source?: string;
  source_type?: string;
  pdf_view_url?: string;
  source_hash?: string;
  token_count?: number;
};

export type QaExecutionStep = {
  index: number;
  kind: "tool" | string;
  tool: string;
  result_count: number;
  evidence_ids: string[];
  note: string;
};

export type QaExecution = {
  mode: "agentic_real" | "classic" | string;
  status: "completed" | "fallback" | "failed" | string;
  stop_reason: string;
  tool_call_count: number;
  steps: QaExecutionStep[];
};

export type QaResponse = {
  answer: string;
  citations: WikiSearchResult[];
  confidence: number;
  agent_trace: string[];
  execution?: QaExecution;
};

export type GraphNode = {
  id: string;
  label: string;
  type: "concept" | "paper";
  description?: string;
  category?: string;
  weight: number;
};

export type GraphLink = {
  source: string;
  target: string;
  relation: string;
  weight: number;
};

export type GraphData = {
  nodes: GraphNode[];
  links: GraphLink[];
};

export type HistoryItem = {
  id: number;
  action: string;
  created_at: string;
  paper_id: number;
  title: string;
  primary_category: string;
};

export type LibraryFolder = {
  id: number;
  parent_id?: number;
  name: string;
  description: string;
  is_system: boolean;
  is_root: boolean;
  item_count: number;
  path: string;
};

export type LibraryItem = Paper & {
  library_item_id: number;
  folder_id: number;
  saved_at: string;
};

export type FolderRecommendation = {
  folder_id: number;
  folder_name: string;
  folder_path: string;
  reason: string;
};
