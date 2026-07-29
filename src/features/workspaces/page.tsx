import {
  AlertCircle,
  CheckCircle2,
  ChevronRight,
  Circle,
  FileText,
  Loader2,
  Plus,
  Quote,
  Trash2,
} from "lucide-react"
import { type ReactNode, useMemo, useState } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  useBuildWorkspaceContextIndexMutation,
  useCreateWorkspaceMutation,
  useLatestWorkspaceBuildJobQuery,
  useLibraryFoldersQuery,
  usePaperSectionQuery,
  useResearchProjectsQuery,
  useWorkspaceContextIndexQuery,
  useWorkspacePaperContextIndexQuery,
  useWorkspacesQuery,
} from "@/lib/query-hooks"
import type {
  PaperContextIndex,
  WorkspaceBuildJob,
  WorkspaceHeaderField,
  WorkspaceHeaderMode,
  WorkspacePaperIndexStatus,
  WorkspacePaperIndexTask,
} from "@/types"

type ResolvedQuote = {
  text: string
  section_id?: string
  match_type?: string
  match_score?: number | null
}

type ResolvedTopic = {
  title: string
  quotes: ResolvedQuote[]
}

type ResolvedPaperDraft = {
  overview?: string
  content: ResolvedTopic[]
}

type SectionTarget = {
  paperId: number
  paperTitle: string
  sectionId: string
}

type ProgressState = "done" | "active" | "idle" | "failed"

function parseResolvedDraft(rawMarkdown?: string): ResolvedPaperDraft | null {
  if (!rawMarkdown) return null
  try {
    const value: unknown = JSON.parse(rawMarkdown)
    if (!value || typeof value !== "object") return null
    const record = value as Record<string, unknown>
    const content = Array.isArray(record.content)
      ? record.content.flatMap((item): ResolvedTopic[] => {
          if (!item || typeof item !== "object") return []
          const topic = item as Record<string, unknown>
          const title = typeof topic.title === "string" ? topic.title.trim() : ""
          if (!title || !Array.isArray(topic.quotes)) return []
          const quotes = topic.quotes.flatMap((quote): ResolvedQuote[] => {
            if (typeof quote === "string" && quote.trim()) {
              return [{ text: quote }]
            }
            if (!quote || typeof quote !== "object") return []
            const entry = quote as Record<string, unknown>
            if (typeof entry.text !== "string" || !entry.text.trim()) return []
            return [{
              text: entry.text,
              section_id: typeof entry.section_id === "string" ? entry.section_id : undefined,
              match_type: typeof entry.match_type === "string" ? entry.match_type : undefined,
              match_score: typeof entry.match_score === "number" ? entry.match_score : null,
            }]
          })
          return [{ title, quotes }]
        })
      : []
    return {
      overview: typeof record.overview === "string" ? record.overview.trim() : undefined,
      content,
    }
  } catch {
    return null
  }
}

function overviewFor(index?: PaperContextIndex, draft?: ResolvedPaperDraft | null) {
  if (draft?.overview) return shortenText(draft.overview)
  const header = index?.header ?? {}
  const problem = String(header.Problem ?? "").trim()
  const method = String(header.Method ?? "").trim()
  return shortenText(
    [problem, method].filter((value) => value && value !== "Not stated").join(" "),
  ) || "暂无概述"
}

function shortenText(value: string, limit = 360) {
  const compact = value.replace(/\s+/g, " ").trim()
  return compact.length <= limit ? compact : `${compact.slice(0, limit - 1).trimEnd()}…`
}

function countDraftEntries(draft?: ResolvedPaperDraft | null) {
  return {
    topicCount: draft?.content.length ?? 0,
    quoteCount: draft?.content.reduce((total, topic) => total + topic.quotes.length, 0) ?? 0,
  }
}

function sectionTitle(content?: string, sectionId?: string) {
  const firstLine = content?.split(/\r?\n/).find((line) => line.trim())
  const title = firstLine?.replace(/^#{1,6}\s*/, "").trim()
  return title || `Section ${sectionId ?? ""}`
}

function ProgressIcon({ state }: { state: ProgressState }) {
  if (state === "done") return <CheckCircle2 className="size-4 shrink-0 text-emerald-600" />
  if (state === "active") return <Loader2 className="size-4 shrink-0 animate-spin text-primary" />
  if (state === "failed") return <AlertCircle className="size-4 shrink-0 text-destructive" />
  return <Circle className="size-4 shrink-0 text-muted-foreground/70" />
}

function ProgressRow({
  state,
  children,
}: {
  state: ProgressState
  children: ReactNode
}) {
  return (
    <div className="flex items-start gap-2 text-sm">
      <ProgressIcon state={state} />
      <div className="min-w-0">{children}</div>
    </div>
  )
}

function taskState(task: WorkspacePaperIndexTask, job: WorkspaceBuildJob): ProgressState {
  if (task.status === "completed") return "done"
  if (task.status === "failed") return "failed"
  if (task.status === "running") return "active"
  if (job.status === "retry_wait" && task.attempt_count > 0) return "active"
  return "idle"
}

function taskLabel(task: WorkspacePaperIndexTask, job: WorkspaceBuildJob) {
  if (task.status === "completed") return "已完成"
  if (task.status === "failed") return "构建失败"
  if (task.status === "running") return "正在构建论文索引"
  if (job.status === "retry_wait" && task.attempt_count > 0) return "正在重试"
  return "等待构建"
}

function BuildTaskProgress({
  workspaceId,
  task,
  job,
}: {
  workspaceId: string
  task: WorkspacePaperIndexTask
  job: WorkspaceBuildJob
}) {
  const l2Query = useWorkspacePaperContextIndexQuery(
    workspaceId,
    task.paper_id,
    task.status === "completed",
  )
  const draft = parseResolvedDraft(l2Query.data?.raw_markdown)
  const { topicCount, quoteCount } = countDraftEntries(draft)
  const state = taskState(task, job)

  return (
    <div className="ml-6 grid gap-0.5 border-l pl-3">
      <ProgressRow state={state}>
        <p className="font-medium">{task.paper_title ?? "论文索引"}</p>
        <p className="text-xs text-muted-foreground">
          {task.status === "completed" && topicCount > 0
            ? `已生成 ${topicCount} 个主题、${quoteCount} 条原文引用`
            : taskLabel(task, job)}
        </p>
      </ProgressRow>
    </div>
  )
}

function BuildProgress({
  workspaceId,
  job,
}: {
  workspaceId: string
  job: WorkspaceBuildJob
}) {
  if (!job.id || job.status === "not_ready") return null

  const tasks = job.tasks ?? []
  const completedCount = tasks.filter((task) => task.status === "completed").length
  const active = ["queued", "running", "retry_wait"].includes(job.status)
  const specState: ProgressState =
    job.phase === "spec" && active ? "active" : job.phase ? "done" : "idle"
  const papersState: ProgressState =
    job.phase === "paper_indexes" && active
      ? "active"
      : ["render", "completed"].includes(job.phase ?? "") || job.status === "completed"
        ? "done"
        : "idle"
  const renderState: ProgressState =
    job.phase === "render" && active
      ? "active"
      : job.status === "completed"
        ? "done"
        : job.status === "failed"
          ? "failed"
          : "idle"
  const headerFields = job.header_spec?.fields ?? []
  const specLabel = job.header_mode === "auto"
    ? specState === "active"
      ? "正在准备论文材料并分析 Workspace Header"
      : job.status === "failed" && job.phase === "spec"
        ? "Header 生成失败"
        : "Header 已生成"
    : specState === "active"
      ? "正在确定 Workspace Header"
      : "已确定 Workspace Header"

  return (
    <details className="rounded-lg border bg-muted/30 p-3" open={active}>
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-xs font-medium text-muted-foreground">
        <span>最近一次索引构建</span>
        <span>{completedCount}/{tasks.length} 篇论文已完成</span>
      </summary>
      <div className="mt-3 grid gap-2">
        <ProgressRow state={specState}>
          {specLabel}
        </ProgressRow>
        {headerFields.length > 0 && job.phase !== "spec" ? (
          <div className="ml-6 flex flex-wrap gap-1.5">
            {headerFields.map((field) => (
              <span key={field.key ?? field.label} className="rounded bg-muted px-2 py-1 text-xs text-muted-foreground">
                {field.label}
              </span>
            ))}
          </div>
        ) : null}
        <ProgressRow state={papersState}>
          {papersState === "active"
            ? `正在构建论文索引 ${completedCount} / ${tasks.length}`
            : `论文索引构建 ${completedCount} / ${tasks.length}`}
        </ProgressRow>
        <div className="grid gap-2">
          {tasks.map((task) => (
            <BuildTaskProgress key={task.id} workspaceId={workspaceId} task={task} job={job} />
          ))}
        </div>
        <ProgressRow state={renderState}>
          {renderState === "active"
            ? "正在汇总 Workspace 一级索引"
            : renderState === "done"
              ? "已生成 Workspace 一级索引"
              : renderState === "failed"
                ? "汇总 Workspace 一级索引失败"
                : "等待汇总 Workspace 一级索引"}
        </ProgressRow>
      </div>
    </details>
  )
}

function PaperIndexCard({
  workspaceId,
  paper,
  onOpenSection,
}: {
  workspaceId: string
  paper: WorkspacePaperIndexStatus
  onOpenSection: (target: SectionTarget) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const l2Query = useWorkspacePaperContextIndexQuery(workspaceId, paper.paper_id)
  const index = l2Query.data
  const draft = parseResolvedDraft(index?.raw_markdown)
  const { topicCount, quoteCount } = countDraftEntries(draft)
  const title = index?.header?.Title ?? paper.paper_title ?? "论文索引"
  const detailOverview = draft?.overview || overviewFor(index, draft)

  return (
    <article className="rounded-lg border bg-background p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <FileText className="size-4 shrink-0 text-primary" />
            <h3 className="font-medium">{title}</h3>
          </div>
          <p className="mt-1 text-sm leading-6 text-muted-foreground">
            {l2Query.isPending ? "正在读取论文索引…" : overviewFor(index, draft)}
          </p>
        </div>
        <span className="rounded bg-muted px-2 py-1 text-xs text-muted-foreground">
          {paper.status === "completed" ? "L2 已就绪" : paper.status === "failed" ? "L2 构建失败" : "L2 需要重建"}
        </span>
      </div>

      {paper.status === "completed" && draft?.content.length ? (
        <p className="mt-2 text-xs text-muted-foreground">
          {draft.content.slice(0, 3).map((topic) => topic.title).join(" · ")}
        </p>
      ) : null}

      {paper.status === "completed" ? (
        <div className="mt-3">
          <Button size="sm" variant="outline" onClick={() => setExpanded((value) => !value)}>
            查看论文索引
            <ChevronRight className={`size-3.5 transition-transform ${expanded ? "rotate-90" : ""}`} />
          </Button>
        </div>
      ) : (
        <p className="mt-2 text-xs text-destructive">
          {paper.error ? "该论文尚未完成索引。" : "该论文索引当前不可用。"}
        </p>
      )}

      {expanded && index ? (
        <div className="mt-3 grid gap-3 border-t pt-3">
          {draft ? (
            <>
              <details className="group rounded border bg-muted/20 p-2">
                <summary className="flex cursor-pointer list-none items-center gap-1 text-sm font-medium">
                  <ChevronRight className="size-3.5 shrink-0 transition-transform group-open:rotate-90" />
                  Overview
                </summary>
                <p className="mt-2 text-sm leading-6">{detailOverview}</p>
              </details>
              <details className="group rounded border bg-muted/20 p-2">
                <summary className="flex cursor-pointer list-none items-center gap-1 text-sm font-medium">
                  <ChevronRight className="size-3.5 shrink-0 transition-transform group-open:rotate-90" />
                  Header
                </summary>
                <div className="mt-2 grid gap-1">
                  {Object.entries(index.header ?? {}).map(([key, value]) => (
                    <details key={key} className="rounded bg-background px-2 py-1.5 text-xs">
                      <summary className="cursor-pointer select-none font-medium text-muted-foreground">
                        {key}
                      </summary>
                      <p className="mt-1.5 leading-5 text-foreground">{value}</p>
                    </details>
                  ))}
                </div>
              </details>
              <div className="grid gap-2">
                <p className="text-xs font-medium text-muted-foreground">
                  Topics · {topicCount} 个主题 / {quoteCount} 条引用
                </p>
                {draft.content.map((topic, topicIndex) => (
                  <details key={`${topic.title}-${topicIndex}`} className="rounded border bg-muted/20 p-2" open={topicIndex === 0}>
                    <summary className="cursor-pointer select-none text-sm font-medium">
                      {topic.title} · {topic.quotes.length} 条引用
                    </summary>
                    <div className="mt-2 grid gap-2">
                      {topic.quotes.map((quote, quoteIndex) => (
                        <div key={`${quote.text}-${quoteIndex}`} className="rounded bg-background p-2 text-sm">
                          <div className="flex gap-2">
                            <Quote className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
                            <p className="leading-6">{quote.text}</p>
                          </div>
                          {quote.section_id ? (
                            <div className="mt-2 flex items-center justify-between gap-2">
                              <span className="text-xs text-muted-foreground">
                                Section {quote.section_id}
                                {quote.match_type ? ` · ${quote.match_type}` : ""}
                              </span>
                              <Button
                                size="sm"
                                variant="ghost"
                                className="h-7 px-2 text-xs"
                                onClick={() => onOpenSection({
                                  paperId: paper.paper_id,
                                  paperTitle: title,
                                  sectionId: quote.section_id ?? "",
                                })}
                              >
                                查看原文
                                <ChevronRight className="size-3.5" />
                              </Button>
                            </div>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  </details>
                ))}
              </div>
            </>
          ) : (
            <p className="text-sm text-muted-foreground">
              这是旧版论文索引，暂不具备结构化内容；可在下方查看原始 Markdown。
            </p>
          )}
          {index.index_markdown ? (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer select-none">查看原始 L2 Markdown</summary>
              <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap rounded bg-muted p-2">
                {index.index_markdown}
              </pre>
            </details>
          ) : null}
        </div>
      ) : null}
    </article>
  )
}

function SectionSheet({
  target,
  onClose,
}: {
  target: SectionTarget | null
  onClose: () => void
}) {
  const sectionQuery = usePaperSectionQuery(
    target?.paperId ?? 0,
    target?.sectionId ?? "",
    Boolean(target),
  )
  const section = sectionQuery.data

  return (
    <Sheet open={Boolean(target)} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full gap-0 p-0 sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle>{target?.paperTitle ?? "论文原文"}</SheetTitle>
          <SheetDescription>
            {target ? `Section ${target.sectionId}` : ""}
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-auto border-t p-4">
          {sectionQuery.isPending ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
              正在读取原文章节…
            </div>
          ) : sectionQuery.isError ? (
            <p className="text-sm text-destructive">
              {sectionQuery.error instanceof Error
                ? sectionQuery.error.message
                : "无法读取原文章节"}
            </p>
          ) : section ? (
            <div className="grid gap-3">
              <div>
                <p className="text-xs text-muted-foreground">Section {section.section_id}</p>
                <h3 className="mt-1 font-medium">{sectionTitle(section.content, section.section_id)}</h3>
              </div>
              <pre className="whitespace-pre-wrap break-words rounded bg-muted p-3 text-sm leading-6">
                {section.content}
              </pre>
            </div>
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  )
}

function WorkspaceIndexCard({
  workspaceId,
}: {
  workspaceId: string
}) {
  const [sectionTarget, setSectionTarget] = useState<SectionTarget | null>(null)
  const [headerMode, setHeaderMode] = useState<WorkspaceHeaderMode>("default")
  const [headerFields, setHeaderFields] = useState<WorkspaceHeaderField[]>([
    { label: "", description: "" },
    { label: "", description: "" },
    { label: "", description: "" },
    { label: "", description: "" },
  ])
  const indexQuery = useWorkspaceContextIndexQuery(workspaceId)
  const buildJobQuery = useLatestWorkspaceBuildJobQuery(workspaceId)
  const buildIndex = useBuildWorkspaceContextIndexMutation(workspaceId)

  const index = indexQuery.data
  const buildJob = buildJobQuery.data
  const isQueued = buildJob?.status === "queued"
  const isRunning = buildJob?.status === "running" || buildJob?.status === "retry_wait"
  const isBuilding = isQueued || isRunning
  const buildFailed = buildJob?.status === "failed"

  let label = "L1 尚未构建"
  if (indexQuery.isPending || buildJobQuery.isPending) {
    label = "正在检查索引状态"
  } else if (isQueued) {
    label = "已加入构建队列"
  } else if (isRunning) {
    label = "正在构建三级索引"
  } else if (buildFailed) {
    label = "三级索引构建失败"
  } else if (index?.status === "stale") {
    label = "L1 已过期，需要重建"
  } else if (index?.status === "completed" && index.error) {
    const completedCount = index.paper_indexes.filter((item) => item.status === "completed").length
    label = `L1 已生成 · ${completedCount}/${index.paper_count} 篇论文索引可用`
  } else if (index?.status === "completed") {
    label = `L1 已就绪 · ${index.paper_count} 篇论文`
  }

  async function handleBuildIndex() {
    try {
      if (headerMode === "custom" && headerFields.some((field) => !field.label.trim())) {
        toast.error("请填写所有自定义栏目名称")
        return
      }
      await buildIndex.mutateAsync({
        header_mode: headerMode,
        ...(headerMode === "custom" ? { header_fields: headerFields } : {}),
      })
      toast.success("已加入索引构建队列")
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "提交索引构建任务失败")
    }
  }

  return (
    <>
      <div className="mt-2 grid gap-3 border-t pt-2">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>{label}</span>
          <Button
            size="sm"
            variant={index?.status === "completed" ? "outline" : "secondary"}
            className="min-h-9"
            disabled={buildIndex.isPending || isBuilding}
            onClick={() => void handleBuildIndex()}
          >
            {buildIndex.isPending || isBuilding ? <Loader2 className="size-3.5 animate-spin" /> : null}
            {buildIndex.isPending
              ? "正在提交"
              : isQueued
                ? "等待构建"
                : isRunning
                  ? "正在构建"
                  : buildFailed
                    ? "重新构建"
                    : index?.status === "completed"
                      ? "重建三级索引"
                      : "构建三级索引"}
          </Button>
        </div>
        {!isBuilding ? (
          <div className="grid gap-2 rounded-lg border bg-muted/20 p-3 text-sm">
            <div>
              <p className="font-medium">Header 设计方式</p>
              <p className="mt-0.5 text-xs text-muted-foreground">
                {headerMode === "default"
                  ? "使用系统预设的通用论文字段"
                  : headerMode === "auto"
                    ? "AI 根据当前 Workspace 论文材料设计适合横向比较的字段"
                    : "自己指定希望从每篇论文中提取的栏目"}
              </p>
            </div>
            <Select value={headerMode} onValueChange={(value) => setHeaderMode(value as WorkspaceHeaderMode)}>
              <SelectTrigger className="h-9">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="default">使用默认字段</SelectItem>
                <SelectItem value="auto">根据论文自动生成</SelectItem>
                <SelectItem value="custom">自定义字段</SelectItem>
              </SelectContent>
            </Select>
            {headerMode === "custom" ? (
              <div className="grid gap-2">
                {headerFields.map((field, index) => (
                  <div key={index} className="grid gap-2 rounded border bg-background p-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto]">
                    <Input
                      value={field.label}
                      onChange={(event) => setHeaderFields((current) => current.map((item, itemIndex) =>
                        itemIndex === index ? { ...item, label: event.target.value } : item,
                      ))}
                      placeholder="栏目名称"
                    />
                    <Input
                      value={field.description}
                      onChange={(event) => setHeaderFields((current) => current.map((item, itemIndex) =>
                        itemIndex === index ? { ...item, description: event.target.value } : item,
                      ))}
                      placeholder="提取说明（可选）"
                    />
                    <div className="flex gap-1">
                      <Button
                        size="icon"
                        variant="ghost"
                        disabled={index === 0}
                        onClick={() => setHeaderFields((current) => {
                          const next = [...current]
                          ;[next[index - 1], next[index]] = [next[index], next[index - 1]]
                          return next
                        })}
                        aria-label="上移字段"
                      >
                        ↑
                      </Button>
                      <Button
                        size="icon"
                        variant="ghost"
                        disabled={index === headerFields.length - 1}
                        onClick={() => setHeaderFields((current) => {
                          const next = [...current]
                          ;[next[index], next[index + 1]] = [next[index + 1], next[index]]
                          return next
                        })}
                        aria-label="下移字段"
                      >
                        ↓
                      </Button>
                      <Button
                        size="icon"
                        variant="ghost"
                        disabled={headerFields.length <= 4}
                        onClick={() => setHeaderFields((current) => current.filter((_, itemIndex) => itemIndex !== index))}
                        aria-label="删除字段"
                      >
                        <Trash2 className="size-4" />
                      </Button>
                    </div>
                  </div>
                ))}
                <Button
                  size="sm"
                  variant="outline"
                  className="w-fit"
                  disabled={headerFields.length >= 8}
                  onClick={() => setHeaderFields((current) => [...current, { label: "", description: "" }])}
                >
                  <Plus className="size-4" />
                  添加字段
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}

        {buildJob ? <BuildProgress workspaceId={workspaceId} job={buildJob} /> : null}

        {indexQuery.isError ? (
          <p className="text-xs text-destructive">
            {indexQuery.error instanceof Error ? indexQuery.error.message : "无法读取 L1 索引状态"}
          </p>
        ) : null}
        {buildJobQuery.isError ? (
          <p className="text-xs text-destructive">
            {buildJobQuery.error instanceof Error ? buildJobQuery.error.message : "无法读取索引构建状态"}
          </p>
        ) : null}
        {buildFailed ? (
          <p className="text-xs text-destructive">
            {buildJob?.error_message || "索引构建失败，请重试"}
          </p>
        ) : null}
        {index?.error ? (
          <p className="text-xs text-amber-700 dark:text-amber-300">
            部分论文未完成索引。
          </p>
        ) : null}

        {index?.status === "completed" ? (
          <details className="rounded-lg border bg-muted/20 p-3">
            <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
              <p className="text-sm font-medium">Workspace 一级索引</p>
              <span className="text-xs text-muted-foreground">
                {index.paper_indexes.filter((paper) => paper.status === "completed").length}/{index.paper_count} 篇可用
              </span>
            </summary>
            <div className="mt-3 grid gap-3">
              {index.paper_indexes.map((paper) => (
                <PaperIndexCard
                  key={paper.paper_id}
                  workspaceId={workspaceId}
                  paper={paper}
                  onOpenSection={setSectionTarget}
                />
              ))}
              {index.index_markdown ? (
                <details className="text-xs text-muted-foreground">
                  <summary className="cursor-pointer select-none">查看原始 L1 Workspace Context Index</summary>
                  <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap rounded bg-muted p-2">
                    {index.index_markdown}
                  </pre>
                </details>
              ) : null}
            </div>
          </details>
        ) : null}
      </div>
      <SectionSheet target={sectionTarget} onClose={() => setSectionTarget(null)} />
    </>
  )
}

export function WorkspacesPage() {
  const workspacesQuery = useWorkspacesQuery()
  const foldersQuery = useLibraryFoldersQuery()
  const projectsQuery = useResearchProjectsQuery("active")
  const createWorkspace = useCreateWorkspaceMutation()
  const [source, setSource] = useState<"project" | "folder">("project")
  const [sourceId, setSourceId] = useState("")
  const [title, setTitle] = useState("")
  const folders = useMemo(
    () => (foldersQuery.data ?? []).filter((folder) => !folder.is_root),
    [foldersQuery.data],
  )

  const create = async () => {
    const cleanedTitle = title.trim()
    if (!cleanedTitle || !sourceId) return
    try {
      await createWorkspace.mutateAsync(
        source === "project"
          ? { title: cleanedTitle, project_id: sourceId }
          : { title: cleanedTitle, folder_id: Number(sourceId) },
      )
      setTitle("")
      setSourceId("")
      toast.success("Workspace 已创建")
    } catch (error) {
      const message = error instanceof Error ? error.message : ""
      toast.error(
        message.includes("workspace title already exists")
          ? "Workspace 名称已存在，请更换名称。"
          : "Workspace 创建失败",
      )
    }
  }

  return (
    <section className="mx-auto grid w-full max-w-4xl gap-5">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Workspace</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          从研究项目或资料库文件夹创建对话上下文。
        </p>
      </header>

      <div className="grid gap-3 rounded-xl border bg-card p-4 md:grid-cols-2">
        <label className="grid gap-1 text-sm font-medium">
          来源
          <Select value={source} onValueChange={(value) => { setSource(value as "project" | "folder"); setSourceId("") }}>
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="project">研究项目</SelectItem>
              <SelectItem value="folder">资料库文件夹</SelectItem>
            </SelectContent>
          </Select>
        </label>
        <label className="grid gap-1 text-sm font-medium">
          {source === "project" ? "研究项目" : "资料库文件夹"}
          <Select value={sourceId || "none"} onValueChange={(value) => setSourceId(value === "none" ? "" : value)}>
            <SelectTrigger><SelectValue placeholder="请选择" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="none" disabled>请选择</SelectItem>
              {source === "project"
                ? (projectsQuery.data ?? []).map((project) => <SelectItem key={project.id} value={project.id}>{project.title}</SelectItem>)
                : folders.map((folder) => <SelectItem key={folder.id} value={String(folder.id)}>{folder.path}</SelectItem>)}
            </SelectContent>
          </Select>
        </label>
        <label className="grid gap-1 text-sm font-medium md:col-span-2">
          Workspace 名称
          <Input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Workspace 名称" />
        </label>
        <div className="md:col-span-2">
          <Button disabled={!title.trim() || !sourceId || createWorkspace.isPending} onClick={() => void create()}>
            创建 Workspace
          </Button>
        </div>
      </div>

      <div className="rounded-xl border bg-card p-4">
        <h2 className="font-semibold">已创建的 Workspace</h2>
        <div className="mt-3 grid gap-2">
          {(workspacesQuery.data ?? []).map((workspace) => (
            <div key={workspace.id} className="rounded-lg border px-3 py-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium">{workspace.title}</span>
                <span className="text-sm text-muted-foreground">
                  {workspace.project_title ?? workspace.folder_name ?? ""}
                </span>
              </div>
              <WorkspaceIndexCard workspaceId={workspace.id} />
            </div>
          ))}
          {!workspacesQuery.data?.length ? (
            <p className="text-sm text-muted-foreground">还没有 Workspace。</p>
          ) : null}
        </div>
      </div>
    </section>
  )
}
