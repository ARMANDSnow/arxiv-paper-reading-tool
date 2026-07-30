import type {
  ChatMessageRepository, ChatThread, FolderRecommendation,
  GraphData, HistoryItem, IngestResult, LibraryFolder, LibraryItem, Note, Paper, PaperContextIndex, PaperL1Overview, PaperProcessingEnqueueResult, PaperSection,
  PaperDocument, PaperSummary, QaResponse,
  ResearchProject, ResearchProjectBacklink, ResearchProjectBatchAddResult,
  ResearchProjectItem, ResearchProjectItemInput, ResearchReportLibraryItem,
  Stats, Subscription, User, WikiSearchResult, Workspace, WorkspaceBuildJob, WorkspaceContextIndex,
  WorkspaceHeaderField, WorkspaceHeaderMode,
} from "./types";

export const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "";

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const headers = new Headers(options?.headers ?? {})
  if (!(options?.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json")
  }
  const response = await fetch(`${API_BASE}${path}`, { ...options, credentials: "include", headers });
  if (!response.ok) {
    const raw = await response.text();
    let message = raw
    try {
      const parsed = JSON.parse(raw) as { detail?: unknown; message?: unknown }
      if (typeof parsed.detail === "string" && parsed.detail.length > 0) message = parsed.detail
      else if (typeof parsed.message === "string" && parsed.message.length > 0) message = parsed.message
    } catch {
      // Keep the raw text when the response body is not JSON.
    }
    throw new Error(message || `HTTP ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export async function fetchCurrentUser(): Promise<User> {
  return request<User>("/api/auth/me");
}

export async function login(username: string, password: string): Promise<User> {
  return request<User>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export async function register(username: string, password: string): Promise<User> {
  return request<User>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export async function logout(): Promise<void> {
  const response = await fetch(`${API_BASE}/api/auth/logout`, {
    method: "POST",
    credentials: "include",
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
}

export async function fetchResearchProjects(status?: "active" | "archived"): Promise<ResearchProject[]> {
  const suffix = status ? `?status=${status}` : ""
  const data = await request<{ items: ResearchProject[] }>(`/api/research/projects${suffix}`)
  return data.items
}

export async function createResearchProject(payload: { title: string; description?: string }): Promise<ResearchProject> {
  return request<ResearchProject>("/api/research/projects", { method: "POST", body: JSON.stringify(payload) })
}

export async function fetchResearchProject(projectId: string): Promise<ResearchProject> {
  return request<ResearchProject>(`/api/research/projects/${projectId}`)
}

export async function updateResearchProject(projectId: string, payload: { title?: string; description?: string }): Promise<ResearchProject> {
  return request<ResearchProject>(`/api/research/projects/${projectId}`, { method: "PATCH", body: JSON.stringify(payload) })
}

export async function deleteResearchProject(projectId: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/api/research/projects/${projectId}`, { method: "DELETE" })
}

export async function setResearchProjectArchived(projectId: string, archived: boolean): Promise<ResearchProject> {
  return request<ResearchProject>(`/api/research/projects/${projectId}/${archived ? "archive" : "restore"}`, { method: "POST" })
}

export async function fetchResearchProjectItems(projectId: string): Promise<ResearchProjectItem[]> {
  const data = await request<{ items: Array<Record<string, unknown>> }>(`/api/research/projects/${projectId}/items`)
  return data.items.map((item) => {
    const status = String(item.dependency_status ?? item.status ?? "inaccessible")
    const source = item.source && typeof item.source === "object" ? item.source as Record<string, unknown> : {}
    const content = source.content && typeof source.content === "object" ? source.content as Record<string, unknown> : {}
    return {
      ...item,
      project_id: String(item.project_id ?? projectId),
      dependency_status: status === "valid" || status === "current" ? "current" : status === "stale" ? "stale" : "inaccessible",
      title: status === "inaccessible" ? null : String(item.title ?? source.title ?? content.title ?? ""),
      subtitle: status === "inaccessible" ? null : String(item.subtitle ?? source.goal ?? source.source_id ?? content.topic ?? ""),
    } as ResearchProjectItem
  })
}

export async function addResearchProjectItem(projectId: string, payload: ResearchProjectItemInput): Promise<ResearchProjectItem> {
  return request<ResearchProjectItem>(`/api/research/projects/${projectId}/items`, { method: "POST", body: JSON.stringify(payload) })
}

export async function addResearchProjectItems(projectId: string, paperIds: number[]): Promise<ResearchProjectBatchAddResult> {
  return request<ResearchProjectBatchAddResult>(`/api/research/projects/${projectId}/items/batch`, {
    method: "POST",
    body: JSON.stringify({ paper_ids: paperIds }),
  })
}

export async function removeResearchProjectItem(projectId: string, itemId: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/api/research/projects/${projectId}/items/${itemId}`, { method: "DELETE" })
}

export async function reorderResearchProjectItems(projectId: string, itemIds: string[]): Promise<ResearchProjectItem[]> {
  const data = await request<{ items: ResearchProjectItem[] }>(`/api/research/projects/${projectId}/items/reorder`, {
    method: "POST", body: JSON.stringify({ item_ids: itemIds }),
  })
  return data.items
}

export async function fetchResearchProjectBacklinks(item: ResearchProjectItemInput): Promise<ResearchProjectBacklink[]> {
  const params = new URLSearchParams({ item_type: item.item_type })
  if (item.item_type === "run") params.set("run_id", item.run_id)
  if (item.item_type === "paper") params.set("paper_id", String(item.paper_id))
  if (item.item_type === "research_report") {
    params.set("artifact_id", item.artifact_id)
    params.set("artifact_version", String(item.artifact_version))
  }
  const data = await request<{ items: ResearchProjectBacklink[] }>(`/api/research/projects/backlinks?${params}`)
  return data.items
}

export async function fetchResearchReportLibrary(): Promise<ResearchReportLibraryItem[]> {
  return []
}

export async function fetchStats(): Promise<Stats> {
  return request<Stats>("/api/stats");
}

export async function fetchPapers(params: Record<string, string | boolean | number | undefined> = {}): Promise<Paper[]> {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== "" && value !== false) {
      search.set(key, String(value));
    }
  });
  const data = await request<{ items: Paper[] }>(`/api/papers?${search.toString()}`);
  return data.items;
}

export async function fetchPaperDetail(id: number): Promise<Paper> {
  return request<Paper>(`/api/papers/${id}`);
}

export async function fetchPaperL1Overview(id: number): Promise<PaperL1Overview> {
  return request<PaperL1Overview>(`/api/papers/${id}/l1-overview`)
}

export async function buildPaperL1Overview(id: number): Promise<PaperL1Overview> {
  return request<PaperL1Overview>(`/api/papers/${id}/l1-overview/build`, {
    method: "POST",
  })
}

export async function fetchPaperSections(id: number): Promise<PaperSection[]> {
  const data = await request<{ items: PaperSection[] }>(`/api/papers/${id}/sections`)
  return data.items
}

export async function fetchPaperSection(
  paperId: number,
  sectionId: string,
): Promise<PaperSection> {
  return request<PaperSection>(
    `/api/papers/${paperId}/sections/${encodeURIComponent(sectionId)}`,
  )
}

export async function fetchPaperContextIndex(id: number): Promise<PaperContextIndex> {
  return request<PaperContextIndex>(`/api/papers/${id}/context-index`)
}

export async function buildPaperContextIndex(id: number): Promise<PaperContextIndex> {
  return request<PaperContextIndex>(`/api/papers/${id}/context-index/build`, { method: "POST" })
}

export async function processPaper(id: number): Promise<Paper> {
  const data = await request<{ paper: Paper }>(`/api/papers/${id}/process`, { method: "POST" });
  return data.paper;
}

export async function parsePaperDocument(id: number): Promise<PaperProcessingEnqueueResult> {
  return request<PaperProcessingEnqueueResult>(`/api/papers/${id}/document/parse`, { method: "POST" });
}

export async function generatePaperSummary(id: number): Promise<PaperSummary> {
  return request<PaperSummary>(`/api/papers/${id}/summaries`, { method: "POST" });
}

export async function fetchPaperChatThreads(paperId: number): Promise<ChatThread[]> {
  const data = await request<{ items: ChatThread[] }>(`/api/papers/${paperId}/chat/threads`);
  return data.items;
}

export async function createPaperChatThread(paperId: number, title = "新对话"): Promise<ChatThread> {
  return request<ChatThread>(`/api/papers/${paperId}/chat/threads`, {
    method: "POST",
    body: JSON.stringify({ title }),
  });
}

export async function fetchWorkspaces(): Promise<Workspace[]> {
  const data = await request<{ items: Workspace[] }>("/api/workspaces")
  return data.items
}

export async function createWorkspace(payload: { title: string; description?: string; project_id?: string; folder_id?: number }): Promise<Workspace> {
  return request<Workspace>("/api/workspaces", { method: "POST", body: JSON.stringify(payload) })
}

export async function fetchWorkspaceContextIndex(workspaceId: string): Promise<WorkspaceContextIndex> {
  return request<WorkspaceContextIndex>(`/api/workspaces/${workspaceId}/context-index`)
}

export async function fetchWorkspacePaperContextIndex(
  workspaceId: string,
  paperId: number,
): Promise<PaperContextIndex> {
  return request<PaperContextIndex>(
    `/api/workspaces/${workspaceId}/papers/${paperId}/context-index`,
  )
}

export async function buildWorkspaceContextIndex(
  workspaceId: string,
  payload: {
    header_mode: WorkspaceHeaderMode;
    header_fields?: WorkspaceHeaderField[];
  } = { header_mode: "default" },
): Promise<WorkspaceBuildJob> {
  return request<WorkspaceBuildJob>(`/api/workspaces/${workspaceId}/context-index/build`, {
    method: "POST",
    body: JSON.stringify(payload),
  })
}

export type WorkspaceAddPaperResult = {
  workspace_id: string
  paper_id: number
  membership_status: "added" | "already_present" | "moved"
}

export async function addPaperToWorkspace(
  workspaceId: string,
  paperId: number,
): Promise<WorkspaceAddPaperResult> {
  return request<WorkspaceAddPaperResult>(
    `/api/workspaces/${workspaceId}/papers/add`,
    {
      method: "POST",
      body: JSON.stringify({ paper_id: paperId }),
    },
  )
}

export async function fetchLatestWorkspaceBuildJob(workspaceId: string): Promise<WorkspaceBuildJob> {
  return request<WorkspaceBuildJob>(`/api/workspaces/${workspaceId}/build-jobs/latest`)
}

export async function updateWorkspace(workspaceId: string, payload: { title?: string; description?: string }): Promise<Workspace> {
  return request<Workspace>(`/api/workspaces/${workspaceId}`, { method: "PATCH", body: JSON.stringify(payload) })
}

export async function deleteWorkspace(workspaceId: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/api/workspaces/${workspaceId}`, { method: "DELETE" })
}

export async function fetchGeneralChatThreads(): Promise<ChatThread[]> {
  const data = await request<{ items: ChatThread[] }>("/api/chat/threads")
  return data.items
}

export async function createGeneralChatThread(title = "新对话", workspaceId?: string): Promise<ChatThread> {
  return request<ChatThread>("/api/chat/threads", {
    method: "POST",
    body: JSON.stringify({ title, workspace_id: workspaceId ?? null }),
  })
}

export async function updateChatThreadWorkspace(threadId: string, workspaceId?: string): Promise<ChatThread> {
  return request<ChatThread>(`/api/chat/threads/${threadId}`, {
    method: "PATCH",
    body: JSON.stringify({ workspace_id: workspaceId ?? null }),
  })
}


export async function updateChatThreadTitle(threadId: string, title: string): Promise<ChatThread> {
  return request<ChatThread>(`/api/chat/threads/${threadId}`, {
    method: "PATCH",
    body: JSON.stringify({ title }),
  })
}

export async function fetchChatMessages(threadId: string): Promise<ChatMessageRepository> {
  return request<ChatMessageRepository>(`/api/chat/threads/${threadId}/messages`);
}

export async function updateChatThreadHead(threadId: string, headId?: string): Promise<ChatThread> {
  return request<ChatThread>(`/api/chat/threads/${threadId}/head`, {
    method: "PATCH",
    body: JSON.stringify({ head_id: headId ?? null }),
  });
}

export async function ingestArxiv(payload: { categories: string[]; keywords: string[]; max_results: number }) {
  return request<IngestResult>("/api/ingest/arxiv", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function ingestSource(
  source: "usenix" | "sigops",
  payload: { venue: string; year: number; keywords?: string[]; max_results: number; proceedings_url?: string }
) {
  return request<IngestResult>(`/api/ingest/${source}`, {
    method: "POST",
    body: JSON.stringify({ categories: [], keywords: payload.keywords ?? [], ...payload })
  });
}

export async function uploadPaper(
  file: File,
  details: { title?: string; authors?: string; year?: number; visibility?: "private" | "public" } = {},
): Promise<Paper> {
  const body = new FormData()
  body.set("file", file)
  if (details.title) body.set("title", details.title)
  if (details.authors) body.set("authors", details.authors)
  if (details.year) body.set("year", String(details.year))
  body.set("visibility", details.visibility ?? "private")
  return request<Paper>("/api/papers/upload", { method: "POST", body })
}

export async function searchWiki(q: string): Promise<WikiSearchResult[]> {
  const data = await request<{ items: WikiSearchResult[] }>(`/api/wiki/search?q=${encodeURIComponent(q)}&limit=8`);
  return data.items;
}

export async function askQuestion(question: string, paperIds: number[] = [], mode: "agentic" | "classic" = "agentic"): Promise<QaResponse> {
  return request<QaResponse>("/api/qa", {
    method: "POST",
    body: JSON.stringify({ question, paper_ids: paperIds, mode })
  });
}

export async function fetchGraph(topic = ""): Promise<GraphData> {
  return request<GraphData>(`/api/graph?topic=${encodeURIComponent(topic)}&limit=42`);
}

export async function toggleFavorite(paperId: number, favorite: boolean): Promise<Paper> {
  return request<Paper>("/api/library/favorites", {
    method: "POST",
    body: JSON.stringify({ paper_id: paperId, favorite })
  });
}

export async function addNote(paperId: number, note: string, comment = ""): Promise<Note> {
  return request<Note>("/api/notes", {
    method: "POST",
    body: JSON.stringify({ paper_id: paperId, note, comment })
  });
}

export async function fetchHistory(): Promise<HistoryItem[]> {
  const data = await request<{ items: HistoryItem[] }>("/api/history?limit=30");
  return data.items;
}

export async function fetchSubscriptions(): Promise<Subscription[]> {
  const data = await request<{ items: Subscription[] }>("/api/subscriptions");
  return data.items;
}

export async function addSubscription(topic: string): Promise<Subscription> {
  return request<Subscription>("/api/subscriptions", {
    method: "POST",
    body: JSON.stringify({ topic })
  });
}

export async function fetchLibraryFolders(): Promise<LibraryFolder[]> {
  const data = await request<{ items: LibraryFolder[] }>("/api/library/folders");
  return data.items;
}

export async function createLibraryFolder(payload: { name: string; parent_id?: number; description?: string }): Promise<LibraryFolder> {
  return request<LibraryFolder>("/api/library/folders", { method: "POST", body: JSON.stringify(payload) });
}

export async function deleteLibraryFolder(folderId: number): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/api/library/folders/${folderId}`, { method: "DELETE" });
}

export async function fetchLibraryItems(folderId?: number): Promise<LibraryItem[]> {
  const suffix = folderId ? `?folder_id=${folderId}` : "";
  const data = await request<{ items: LibraryItem[] }>(`/api/library/items${suffix}`);
  return data.items;
}

export async function moveLibraryItem(itemId: number, folderId: number): Promise<LibraryItem> {
  return request<LibraryItem>(`/api/library/items/${itemId}/move`, {
    method: "POST",
    body: JSON.stringify({ folder_id: folderId })
  });
}

export async function recommendLibraryFolder(itemId: number): Promise<FolderRecommendation> {
  return request<FolderRecommendation>(`/api/library/items/${itemId}/recommend-folder`, { method: "POST" });
}
