import { useEffect } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  addNote,
  addSubscription,
  askQuestion,
  fetchGraph,
  fetchHistory,
  fetchLibraryFolders,
  fetchLibraryItems,
  fetchPaperDetail,
  fetchPaperL1Overview,
  fetchPaperContextIndex,
  fetchPaperSection,
  fetchPaperSections,
  fetchPapers,
  fetchStats,
  fetchSubscriptions,
  createLibraryFolder,
  deleteLibraryFolder,
  ingestArxiv,
  ingestSource,
  processPaper,
  parsePaperDocument,
  generatePaperSummary,
  moveLibraryItem,
  recommendLibraryFolder,
  searchWiki,
  toggleFavorite,
  uploadPaper,
  fetchCurrentUser,
  fetchGeneralChatThreads,
  createGeneralChatThread,
  updateChatThreadTitle,
  updateChatThreadWorkspace,
  addResearchProjectItem,
  addResearchProjectItems,
  createResearchProject,
  deleteResearchProject,
  fetchResearchProjectBacklinks,
  fetchResearchProject,
  fetchResearchProjectItems,
  fetchResearchProjects,
  fetchResearchReportLibrary,
  removeResearchProjectItem,
  reorderResearchProjectItems,
  setResearchProjectArchived,
  updateResearchProject,
  fetchWorkspaces,
  fetchWorkspaceContextIndex,
  fetchWorkspacePaperContextIndex,
  fetchLatestWorkspaceBuildJob,
  buildWorkspaceContextIndex,
  buildPaperL1Overview,
  buildPaperContextIndex,
  createWorkspace,
  updateWorkspace,
  deleteWorkspace,
} from "@/api"
import type {
  ResearchProjectItemInput,
} from "@/types"

export type PaperFilters = {
  q?: string
  category?: string
  concept?: string
  favorite?: boolean
  limit?: number
}

export type GraphFilters = {
  topic?: string
}

export type RouteHandle = {
  title: string
  navLabel?: string
}

export const queryKeys = {
  currentUser: ["current-user"] as const,
  stats: ["stats"] as const,
  papers: (filters: PaperFilters = {}) => ["papers", filters] as const,
  paper: (id: number) => ["paper", id] as const,
  paperL1Overview: (id: number) => ["paper-l1-overview", id] as const,
  paperContextIndex: (id: number) => ["paper-context-index", id] as const,
  paperSection: (paperId: number, sectionId: string) =>
    ["paper-section", paperId, sectionId] as const,
  paperSections: (id: number) => ["paper-sections", id] as const,
  wikiSearch: (q: string) => ["wiki-search", q] as const,
  qa: ["qa"] as const,
  graph: (filters: GraphFilters = {}) => ["graph", filters] as const,
  history: ["history"] as const,
  subscriptions: ["subscriptions"] as const,
  libraryFolders: ["library-folders"] as const,
  libraryItems: (folderId?: number) => ["library-items", folderId ?? "all"] as const,
  researchProjects: (status?: "active" | "archived") => ["research-projects", status ?? "all"] as const,
  researchProject: (id: string) => ["research-project", id] as const,
  researchProjectItems: (id: string) => ["research-project", id, "items"] as const,
  researchProjectBacklinks: (item: ResearchProjectItemInput) => ["research-project-backlinks", item] as const,
  researchReportLibrary: ["research-report-library"] as const,
  chatThreads: ["chat-threads"] as const,
  workspaces: ["workspaces"] as const,
  workspaceContextIndex: (id: string) => ["workspace-context-index", id] as const,
  workspacePaperContextIndex: (workspaceId: string, paperId: number) =>
    ["workspace-paper-context-index", workspaceId, paperId] as const,
  workspaceBuildJob: (id: string) => ["workspace-build-job", id] as const,
}

function invalidateResearchProject(queryClient: ReturnType<typeof useQueryClient>, projectId: string) {
  void queryClient.invalidateQueries({ queryKey: queryKeys.researchProject(projectId) })
  void queryClient.invalidateQueries({ queryKey: ["research-projects"] })
}

export function useResearchProjectsQuery(status?: "active" | "archived") {
  return useQuery({ queryKey: queryKeys.researchProjects(status), queryFn: () => fetchResearchProjects(status), retry: false })
}

export function useResearchProjectQuery(projectId: string) {
  return useQuery({ queryKey: queryKeys.researchProject(projectId), queryFn: () => fetchResearchProject(projectId), enabled: Boolean(projectId) })
}

export function useCreateResearchProjectMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: createResearchProject,
    onSuccess: (project) => {
      queryClient.setQueryData(queryKeys.researchProject(project.id), project)
      void queryClient.invalidateQueries({ queryKey: ["research-projects"] })
    },
  })
}

export function useUpdateResearchProjectMutation(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { title?: string; description?: string }) => updateResearchProject(projectId, payload),
    onSuccess: (project) => {
      queryClient.setQueryData(queryKeys.researchProject(project.id), project)
      void queryClient.invalidateQueries({ queryKey: ["research-projects"] })
    },
  })
}

export function useDeleteResearchProjectMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: deleteResearchProject,
    onSuccess: (_result, projectId) => {
      queryClient.removeQueries({ queryKey: queryKeys.researchProject(projectId) })
      void queryClient.invalidateQueries({ queryKey: ["research-projects"] })
    },
  })
}

export function useSetResearchProjectArchivedMutation(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (archived: boolean) => setResearchProjectArchived(projectId, archived),
    onSuccess: (project) => {
      queryClient.setQueryData(queryKeys.researchProject(project.id), project)
      void queryClient.invalidateQueries({ queryKey: ["research-projects"] })
    },
  })
}

export function useResearchProjectItemsQuery(projectId: string) {
  return useQuery({ queryKey: queryKeys.researchProjectItems(projectId), queryFn: () => fetchResearchProjectItems(projectId), enabled: Boolean(projectId), refetchOnWindowFocus: "always" })
}

export function useAddResearchProjectItemMutation(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (item: ResearchProjectItemInput) => addResearchProjectItem(projectId, item),
    onSuccess: () => {
      invalidateResearchProject(queryClient, projectId)
      void queryClient.invalidateQueries({ queryKey: queryKeys.researchProjectItems(projectId) })
      void queryClient.invalidateQueries({ queryKey: ["research-project-backlinks"] })
    },
  })
}

export function useAddResearchProjectItemsMutation(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (paperIds: number[]) => addResearchProjectItems(projectId, paperIds),
    onSuccess: () => {
      invalidateResearchProject(queryClient, projectId)
      void queryClient.invalidateQueries({ queryKey: queryKeys.researchProjectItems(projectId) })
      void queryClient.invalidateQueries({ queryKey: ["research-project-backlinks"] })
    },
  })
}

export function useRemoveResearchProjectItemMutation(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (itemId: string) => removeResearchProjectItem(projectId, itemId),
    onSuccess: () => {
      invalidateResearchProject(queryClient, projectId)
      void queryClient.invalidateQueries({ queryKey: queryKeys.researchProjectItems(projectId) })
    },
  })
}

export function useReorderResearchProjectItemsMutation(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (itemIds: string[]) => reorderResearchProjectItems(projectId, itemIds),
    onSuccess: (items) => queryClient.setQueryData(queryKeys.researchProjectItems(projectId), items),
  })
}

export function useResearchProjectBacklinksQuery(item: ResearchProjectItemInput, enabled = true) {
  return useQuery({ queryKey: queryKeys.researchProjectBacklinks(item), queryFn: () => fetchResearchProjectBacklinks(item), enabled })
}

export function useResearchReportLibraryQuery() {
  return useQuery({ queryKey: queryKeys.researchReportLibrary, queryFn: fetchResearchReportLibrary, refetchOnWindowFocus: "always" })
}

export function useWorkspacesQuery() {
  return useQuery({ queryKey: queryKeys.workspaces, queryFn: fetchWorkspaces })
}

export function useWorkspaceContextIndexQuery(workspaceId: string) {
  return useQuery({
    queryKey: queryKeys.workspaceContextIndex(workspaceId),
    queryFn: () => fetchWorkspaceContextIndex(workspaceId),
    enabled: Boolean(workspaceId),
  })
}

export function useWorkspacePaperContextIndexQuery(
  workspaceId: string,
  paperId: number,
  enabled = true,
) {
  return useQuery({
    queryKey: queryKeys.workspacePaperContextIndex(workspaceId, paperId),
    queryFn: () => fetchWorkspacePaperContextIndex(workspaceId, paperId),
    enabled: enabled && Boolean(workspaceId) && Number.isFinite(paperId) && paperId > 0,
  })
}

export function useLatestWorkspaceBuildJobQuery(workspaceId: string) {
  const queryClient = useQueryClient()

  const query = useQuery({
    queryKey: queryKeys.workspaceBuildJob(workspaceId),
    queryFn: () => fetchLatestWorkspaceBuildJob(workspaceId),
    enabled: Boolean(workspaceId),
    refetchInterval: (currentQuery) => {
      const status = currentQuery.state.data?.status

      return status && ["queued", "running", "retry_wait"].includes(status)
        ? 2_000
        : false
    },
  })

  useEffect(() => {
    if (query.data?.status === "completed") {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.workspaceContextIndex(workspaceId),
      })
    }
  }, [query.data?.status, queryClient, workspaceId])

  return query
}

export function useBuildWorkspaceContextIndexMutation(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: Parameters<typeof buildWorkspaceContextIndex>[1]) =>
      buildWorkspaceContextIndex(workspaceId, payload),
    onSuccess: (job) => {
      queryClient.setQueryData(queryKeys.workspaceBuildJob(workspaceId), job)
    },
  })
}

export function useGeneralChatThreadsQuery() {
  return useQuery({ queryKey: queryKeys.chatThreads, queryFn: fetchGeneralChatThreads })
}

export function useCreateGeneralChatThreadMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload?: string | { title?: string; workspaceId?: string }) => {
      const value = typeof payload === "string" ? { title: payload } : payload
      return createGeneralChatThread(value?.title, value?.workspaceId)
    },
    onSuccess: (thread) => {
      queryClient.setQueryData(queryKeys.chatThreads, (current: typeof thread[] | undefined) => [
        thread,
        ...(current ?? []).filter((item) => item.id !== thread.id),
      ])
    },
  })
}

export function useUpdateChatThreadWorkspaceMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ threadId, workspaceId }: { threadId: string; workspaceId?: string }) =>
      updateChatThreadWorkspace(threadId, workspaceId),
    onSuccess: (thread) => {
      queryClient.setQueryData(queryKeys.chatThreads, (current: typeof thread[] | undefined) =>
        (current ?? []).map((item) => item.id === thread.id ? thread : item),
      )
    },
  })
}


export function useUpdateChatThreadTitleMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ threadId, title }: { threadId: string; title: string }) =>
      updateChatThreadTitle(threadId, title),
    onSuccess: (thread) => {
      queryClient.setQueryData(queryKeys.chatThreads, (current: typeof thread[] | undefined) =>
        (current ?? []).map((item) => item.id === thread.id ? thread : item),
      )
    },
  })
}

export function useCreateWorkspaceMutation() {
  const queryClient = useQueryClient()
  return useMutation({ mutationFn: createWorkspace, onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.workspaces }) })
}

export function useUpdateWorkspaceMutation(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({ mutationFn: (payload: { title?: string; description?: string }) => updateWorkspace(workspaceId, payload), onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.workspaces }) })
}

export function useDeleteWorkspaceMutation() {
  const queryClient = useQueryClient()
  return useMutation({ mutationFn: deleteWorkspace, onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.workspaces }) })
}

export function useCurrentUserQuery() {
  return useQuery({
    queryKey: queryKeys.currentUser,
    queryFn: fetchCurrentUser,
    retry: false,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
  })
}

export function useStatsQuery() {
  return useQuery({ queryKey: queryKeys.stats, queryFn: fetchStats })
}

export function usePapersQuery(filters: PaperFilters = {}) {
  return useQuery({
    queryKey: queryKeys.papers(filters),
    queryFn: () => fetchPapers(filters),
    refetchInterval: (query) => query.state.data?.some((paper) =>
      ["queued", "download", "parse", "index", "retry_wait"].includes(paper.preparation.status)
    ) ? 2_000 : false,
  })
}

export function usePaperQuery(id: number) {
  return useQuery({
    queryKey: queryKeys.paper(id),
    queryFn: () => fetchPaperDetail(id),
    enabled: Number.isFinite(id) && id > 0,
    refetchInterval: (query) => {
      const status = query.state.data?.preparation.status
      return status && ["queued", "download", "parse", "index", "retry_wait"].includes(status) ? 2_000 : false
    },
  })
}

export function usePaperL1OverviewQuery(id: number, enabled = true) {
  return useQuery({
    queryKey: queryKeys.paperL1Overview(id),
    queryFn: () => fetchPaperL1Overview(id),
    enabled: enabled && Number.isFinite(id) && id > 0,
    refetchInterval: (query) =>
      ["queued", "running"].includes(query.state.data?.status ?? "")
        ? 2_000
        : false,
  })
}

export function useBuildPaperL1OverviewMutation(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => buildPaperL1Overview(id),
    onSuccess: (overview) => {
      queryClient.setQueryData(queryKeys.paperL1Overview(id), overview)
      void queryClient.invalidateQueries({ queryKey: queryKeys.paper(id) })
      void queryClient.invalidateQueries({ queryKey: ["papers"] })
    },
  })
}

export function usePaperSectionsQuery(id: number, enabled = true) {
  return useQuery({
    queryKey: queryKeys.paperSections(id),
    queryFn: () => fetchPaperSections(id),
    enabled: enabled && Number.isFinite(id) && id > 0,
  })
}

export function usePaperContextIndexQuery(id: number, enabled = true) {
  return useQuery({
    queryKey: queryKeys.paperContextIndex(id),
    queryFn: () => fetchPaperContextIndex(id),
    enabled: enabled && Number.isFinite(id) && id > 0,
  })
}

export function usePaperSectionQuery(
  paperId: number,
  sectionId: string,
  enabled = true,
) {
  return useQuery({
    queryKey: queryKeys.paperSection(paperId, sectionId),
    queryFn: () => fetchPaperSection(paperId, sectionId),
    enabled: enabled && Number.isFinite(paperId) && paperId > 0 && Boolean(sectionId),
  })
}

export function useBuildPaperContextIndexMutation(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => buildPaperContextIndex(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.paperContextIndex(id) })
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces })
    },
  })
}

export function useWikiSearchQuery(q: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.wikiSearch(q),
    queryFn: () => searchWiki(q),
    enabled: enabled && q.trim().length > 0,
  })
}

export function useGraphQuery(topic: string) {
  return useQuery({
    queryKey: queryKeys.graph({ topic }),
    queryFn: () => fetchGraph(topic),
  })
}

export function useHistoryQuery() {
  return useQuery({ queryKey: queryKeys.history, queryFn: fetchHistory })
}

export function useSubscriptionsQuery() {
  return useQuery({ queryKey: queryKeys.subscriptions, queryFn: fetchSubscriptions })
}

export function useLibraryFoldersQuery() {
  return useQuery({ queryKey: queryKeys.libraryFolders, queryFn: fetchLibraryFolders, retry: false })
}

export function useLibraryItemsQuery(folderId?: number) {
  return useQuery({ queryKey: queryKeys.libraryItems(folderId), queryFn: () => fetchLibraryItems(folderId), retry: false })
}

export function useIngestArxivMutation() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ingestArxiv,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["papers"] })
      queryClient.invalidateQueries({ queryKey: queryKeys.stats })
      queryClient.invalidateQueries({ queryKey: ["graph"] })
    },
  })
}


export function useCreateLibraryFolderMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: createLibraryFolder,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.libraryFolders }),
  })
}

export function useDeleteLibraryFolderMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: deleteLibraryFolder,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.libraryFolders }),
  })
}

export function useMoveLibraryItemMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ itemId, folderId }: { itemId: number; folderId: number }) => moveLibraryItem(itemId, folderId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["library-items"] })
      queryClient.invalidateQueries({ queryKey: queryKeys.libraryFolders })
    },
  })
}

export function useRecommendLibraryFolderMutation() {
  return useMutation({ mutationFn: recommendLibraryFolder })
}

export function useIngestSourceMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ source, ...payload }: { source: "usenix" | "sigops"; venue: string; year: number; max_results: number }) =>
      ingestSource(source, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["papers"] })
      queryClient.invalidateQueries({ queryKey: queryKeys.stats })
    },
  })
}

export function useUploadPaperMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ file, title, authors, year, visibility }: {
      file: File
      title?: string
      authors?: string
      year?: number
      visibility?: "private" | "public"
    }) => uploadPaper(file, { title, authors, year, visibility }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["papers"] })
      queryClient.invalidateQueries({ queryKey: queryKeys.stats })
    },
  })
}

export function useFavoriteMutation() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ paperId, favorite }: { paperId: number; favorite: boolean }) =>
      toggleFavorite(paperId, favorite),
    onSuccess: (paper) => {
      queryClient.invalidateQueries({ queryKey: ["papers"] })
      queryClient.invalidateQueries({ queryKey: queryKeys.paper(paper.id) })
      queryClient.invalidateQueries({ queryKey: queryKeys.stats })
      queryClient.invalidateQueries({ queryKey: ["library-items"] })
      queryClient.invalidateQueries({ queryKey: queryKeys.libraryFolders })
    },
  })
}

export function useProcessPaperMutation() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: processPaper,
    onSuccess: (paper) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.paper(paper.id) })
      queryClient.invalidateQueries({ queryKey: ["papers"] })
      queryClient.invalidateQueries({ queryKey: queryKeys.stats })
      queryClient.invalidateQueries({ queryKey: ["graph"] })
    },
  })
}

export function useParsePaperDocumentMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: parsePaperDocument,
    onSuccess: (result, paperId) => {
      void result
      queryClient.invalidateQueries({ queryKey: queryKeys.paper(paperId) })
      queryClient.invalidateQueries({ queryKey: queryKeys.paperSections(paperId) })
    },
  })
}

export function useGeneratePaperSummaryMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: generatePaperSummary,
    onSuccess: (summary, paperId) => {
      void summary
      queryClient.invalidateQueries({ queryKey: queryKeys.paper(paperId) })
    },
  })
}

export function useAddNoteMutation() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ paperId, note, comment }: { paperId: number; note: string; comment?: string }) =>
      addNote(paperId, note, comment),
    onSuccess: (note) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.paper(note.paper_id) })
      queryClient.invalidateQueries({ queryKey: queryKeys.stats })
      queryClient.invalidateQueries({ queryKey: queryKeys.history })
    },
  })
}

export function useAddSubscriptionMutation() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ topic }: { topic: string }) => addSubscription(topic),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.subscriptions })
    },
  })
}

export function useAskQuestionMutation() {
  return useMutation({
    mutationKey: queryKeys.qa,
    mutationFn: ({ question, paperIds = [], mode = "agentic" }: { question: string; paperIds?: number[]; mode?: "agentic" | "classic" }) =>
      askQuestion(question, paperIds, mode),
  })
}
