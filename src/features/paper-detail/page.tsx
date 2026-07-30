import {
  ArrowLeft,
  BookOpen,
  Bot,
  Columns2,
  Download,
  ExternalLink,
  FileText,
  Loader2,
  NotebookPen,
  PanelLeft,
  Plus,
  RefreshCw,
  Sparkles,
  Star,
} from "lucide-react"
import { FormEvent, useEffect, useMemo, useRef, useState } from "react"
import { Link, useParams, useSearchParams } from "react-router"
import { toast } from "sonner"
import { AppEmptyState } from "@/components/common/empty-state"
import { LoadingState } from "@/components/common/loading-state"
import { MarkdownBlock } from "@/components/common/markdown-block"
import { PreparationBadge } from "@/components/common/status-badge"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import {
  useAddNoteMutation,
  useAddResearchProjectItemsMutation,
  useBuildPaperL1OverviewMutation,
  useFavoriteMutation,
  useGeneratePaperSummaryMutation,
  usePaperContextIndexQuery,
  usePaperL1OverviewQuery,
  usePaperSectionsQuery,
  usePaperQuery,
  useParsePaperDocumentMutation,
  useResearchProjectBacklinksQuery,
  useResearchProjectsQuery,
} from "@/lib/query-hooks"
import { cn } from "@/lib/utils"
import { formatLocalDateTime, formatPublishedAt } from "@/lib/date-time"
import { PaperChat } from "./paper-chat"

type LayoutMode = "reading" | "split" | "chat"
type WorkspaceTab = "source" | "summary" | "notes"

export function PaperDetailPage() {
  const { paperId = "" } = useParams()
  const [searchParams] = useSearchParams()
  const id = Number(paperId)
  const evidenceSectionId = searchParams.get("section") ?? ""
  const targetProjectId = searchParams.get("project_id") ?? ""
  const hasEvidenceTarget = Boolean(evidenceSectionId)
  const paperQuery = usePaperQuery(id)
  const projectBacklinks = useResearchProjectBacklinksQuery({ item_type: "paper", paper_id: id }, Number.isInteger(id) && id > 0)
  const projectsQuery = useResearchProjectsQuery("active")
  const sectionsQuery = usePaperSectionsQuery(id, paperQuery.data?.preparation.status === "ready")
  const paperIndexQuery = usePaperContextIndexQuery(id, paperQuery.data?.preparation.status === "ready")
  const paperL1Query = usePaperL1OverviewQuery(id, paperQuery.data?.document?.status === "completed")
  const favoriteMutation = useFavoriteMutation()
  const buildPaperL1 = useBuildPaperL1OverviewMutation(id)
  const parseMutation = useParsePaperDocumentMutation()
  const summaryMutation = useGeneratePaperSummaryMutation()
  const addNoteMutation = useAddNoteMutation()
  const [layout, setLayout] = useState<LayoutMode>("split")
  const [workspaceTab, setWorkspaceTab] = useState<WorkspaceTab>(hasEvidenceTarget ? "source" : "summary")
  const [sourceView, setSourceView] = useState<"pdf" | "text">(hasEvidenceTarget ? "text" : "pdf")
  const evidenceRef = useRef<HTMLElement>(null)
  const [note, setNote] = useState("")
  const [comment, setComment] = useState("")
  const [selectedProjectId, setSelectedProjectId] = useState(targetProjectId)
  const addToProjectMutation = useAddResearchProjectItemsMutation(selectedProjectId)
  const paper = paperQuery.data
  const evidenceSection = sectionsQuery.data?.find((section) => section.section_id === evidenceSectionId)
  const activeProjects = useMemo(() => projectsQuery.data ?? [], [projectsQuery.data])
  const linkedProjectIds = useMemo(
    () => new Set((projectBacklinks.data ?? []).map((item) => item.project_id)),
    [projectBacklinks.data],
  )
  const selectedProjectAlreadyContainsPaper = linkedProjectIds.has(selectedProjectId)

  useEffect(() => {
    if (!hasEvidenceTarget || !evidenceSection) return
    setWorkspaceTab("source")
    setSourceView("text")
    requestAnimationFrame(() => {
      evidenceRef.current?.scrollIntoView({ block: "center" })
      evidenceRef.current?.focus()
    })
  }, [evidenceSection, hasEvidenceTarget])

  useEffect(() => {
    if (projectsQuery.isLoading) return
    setSelectedProjectId((current) => {
      if (targetProjectId && activeProjects.some((project) => project.id === targetProjectId)) return targetProjectId
      if (activeProjects.some((project) => project.id === current)) return current
      return ""
    })
  }, [activeProjects, projectsQuery.isLoading, targetProjectId])

  const currentSummary = useMemo(
    () => paper?.summaries?.find((summary) => Boolean(summary.is_active)) ?? paper?.summaries?.[0],
    [paper?.summaries],
  )

  if (paperQuery.isLoading) return <LoadingState label="正在加载论文工作台" skeleton />
  if (!paper) {
    return <AppEmptyState title="没有找到论文" description="请回到论文库选择一篇可用论文。" action={<Button asChild variant="outline"><Link to="/papers">返回论文库</Link></Button>} />
  }

  const documentReady = paper.document?.status === "completed"
  const preparationActive = ["queued", "download", "parse", "index", "retry_wait"].includes(paper.preparation.status)
  const pdfUrl = paper.pdf.view_url
  const busy = favoriteMutation.isPending || parseMutation.isPending || summaryMutation.isPending || addNoteMutation.isPending || addToProjectMutation.isPending
  const paperIndex = paperIndexQuery.data
  const paperL1 = paperL1Query.data ?? paper?.paper_l1

  const onParse = async () => {
    try {
      await parseMutation.mutateAsync(paper.id)
      toast.success("论文已进入后台加工队列。")
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "论文解析失败")
    }
  }

  const onSummary = async () => {
    try {
      await summaryMutation.mutateAsync(paper.id)
      toast.success(currentSummary ? "已生成新的概要版本。" : "论文概要已生成。")
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "概要生成失败")
    }
  }

  const onRetryPaperL1 = async () => {
    try {
      await buildPaperL1.mutateAsync()
      toast.success("\u68c0\u7d22\u6458\u8981\u5df2\u52a0\u5165\u751f\u6210\u961f\u5217\u3002")
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : "\u63d0\u4ea4\u68c0\u7d22\u6458\u8981\u751f\u6210\u4efb\u52a1\u5931\u8d25",
      )
    }
  }

  const onFavorite = async () => {
    try {
      await favoriteMutation.mutateAsync({ paperId: paper.id, favorite: !paper.is_favorite })
      toast.success(paper.is_favorite ? "已取消收藏。" : "已收藏论文。")
    } catch {
      toast.error("收藏状态更新失败。")
    }
  }

  const onSubmitNote = async (event: FormEvent) => {
    event.preventDefault()
    if (!note.trim()) return
    try {
      await addNoteMutation.mutateAsync({ paperId: paper.id, note: note.trim(), comment: comment.trim() })
      setNote("")
      setComment("")
      toast.success("笔记已保存。")
    } catch {
      toast.error("笔记保存失败。")
    }
  }

  const onAddToProject = async () => {
    if (!selectedProjectId || selectedProjectAlreadyContainsPaper) return
    try {
      await addToProjectMutation.mutateAsync([paper.id])
      toast.success("论文已加入研究项目。")
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加入研究项目失败。")
    }
  }

  return (
    <section className="grid gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button asChild variant="ghost" className="min-h-11 px-2"><Link to={targetProjectId ? `/papers?project_id=${encodeURIComponent(targetProjectId)}` : "/papers"}><ArrowLeft className="size-4" />返回论文库</Link></Button>
        <div className="inline-flex rounded-lg border bg-card p-1" aria-label="工作台布局">
          <Button size="sm" className="min-h-11" variant={layout === "reading" ? "secondary" : "ghost"} onClick={() => setLayout("reading")}><PanelLeft className="size-4" />阅读</Button>
          <Button size="sm" className="min-h-11" variant={layout === "split" ? "secondary" : "ghost"} onClick={() => setLayout("split")}><Columns2 className="size-4" />并排</Button>
          <Button size="sm" className="min-h-11" variant={layout === "chat" ? "secondary" : "ghost"} onClick={() => setLayout("chat")}><Bot className="size-4" />Chat</Button>
        </div>
      </div>

      <Card>
        <CardContent className="grid gap-4 p-4 lg:grid-cols-[minmax(0,1fr)_auto]">
          <div className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge className="rounded-full bg-primary/10 text-primary hover:bg-primary/10">{paper.primary_category}</Badge>
              <PreparationBadge status={paper.preparation.status} />
              {documentReady ? <Badge variant="secondary" className="rounded-full">全文 {paper.document?.token_count.toLocaleString()} tokens</Badge> : null}
              {documentReady ? (
                paperL1Query.isPending && !paperL1 ? (
                  <Badge variant="outline" className="rounded-full">
                    <Loader2 className="size-3 animate-spin" />
                    {"\u6b63\u5728\u8bfb\u53d6\u68c0\u7d22\u6458\u8981\u72b6\u6001"}
                  </Badge>
                ) : paperL1?.status === "completed" ? (
                  <Badge variant="secondary" className="rounded-full">
                    {"\u68c0\u7d22\u6458\u8981\u5df2\u751f\u6210"}
                  </Badge>
                ) : paperL1?.status === "failed" ? (
                  <Badge variant="destructive" className="rounded-full">
                    {"\u68c0\u7d22\u6458\u8981\u751f\u6210\u5931\u8d25"}
                  </Badge>
                ) : (
                  <Badge variant="outline" className="rounded-full">
                    <Loader2 className="size-3 animate-spin" />
                    {"\u6b63\u5728\u751f\u6210\u68c0\u7d22\u6458\u8981"}
                  </Badge>
                )
              ) : null}
            </div>
            <h1 className="text-2xl font-semibold leading-tight md:text-3xl">{paper.title}</h1>
            <p className="line-clamp-3 max-w-5xl text-sm leading-6 text-muted-foreground">{paper.abstract}</p>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
              <span>{paper.authors.join("、") || "作者未知"}</span><span>{formatPublishedAt(paper.published_at, paper.source)}</span><span>{paper.venue ?? paper.source}</span>
            </div>
          </div>
          <div className="flex flex-wrap items-start gap-2 lg:justify-end">
            <Button variant={paper.is_favorite ? "secondary" : "outline"} size="icon" className="size-11" onClick={onFavorite} disabled={busy} aria-label={paper.is_favorite ? "取消收藏" : "收藏"} aria-pressed={paper.is_favorite}>
              <Star className={cn("size-4", paper.is_favorite && "fill-current")} />
            </Button>
            {paper.preparation.status !== "ready" ? <Button variant="outline" className="min-h-11" onClick={onParse} disabled={busy || preparationActive || !paper.pdf.source_available}>
              {parseMutation.isPending || preparationActive ? <Loader2 className="size-4 animate-spin" /> : <FileText className="size-4" />}{preparationActive ? "后台加工中" : documentReady ? "重新加工全文" : paper.preparation.status === "failed" ? "重试全文加工" : "加入加工队列"}
            </Button> : null}
            <Button className="min-h-11" onClick={onSummary} disabled={busy || !documentReady}>
              {summaryMutation.isPending ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />}{currentSummary ? "重新生成概要" : "生成概要"}
            </Button>
            {documentReady && paperL1?.status === "failed" ? (
              <Button
                variant="outline"
                className="min-h-11"
                onClick={onRetryPaperL1}
                disabled={buildPaperL1.isPending}
              >
                {buildPaperL1.isPending ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
                {"\u91cd\u8bd5\u751f\u6210\u68c0\u7d22\u6458\u8981"}
              </Button>
            ) : null}
            {paper.pdf.download_url ? <Button asChild variant="outline" size="icon" className="size-11"><a href={paper.pdf.download_url} aria-label="下载 PDF"><Download className="size-4" /></a></Button> : null}
            {paper.source_url ? <Button asChild variant="outline" size="icon" className="size-11"><a href={paper.source_url} target="_blank" rel="noreferrer" aria-label="来源页面"><ExternalLink className="size-4" /></a></Button> : null}
          </div>
        </CardContent>
      </Card>

      <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs text-muted-foreground"><span>所属研究项目：</span>{projectBacklinks.isLoading ? <span>正在读取…</span> : (projectBacklinks.data ?? []).length ? projectBacklinks.data?.map((item) => <Button key={item.project_id} asChild variant="link" className="h-auto min-h-11 px-1"><Link to={`/library/projects/${item.project_id}`}>{item.project_title}</Link></Button>) : <span>尚未加入</span>}</div>

      <Card className="border-primary/30">
        <CardContent className="flex flex-wrap items-end gap-3 p-4">
          <div className="grid min-w-[220px] flex-1 gap-2"><Label htmlFor="paper-project-select">加入研究项目</Label><Select value={selectedProjectId || undefined} onValueChange={setSelectedProjectId} disabled={projectsQuery.isLoading || !activeProjects.length || addToProjectMutation.isPending}><SelectTrigger id="paper-project-select" className="min-h-11"><SelectValue placeholder={projectsQuery.isLoading ? "正在读取项目" : activeProjects.length ? "选择一个进行中的项目" : "暂无进行中的项目"} /></SelectTrigger><SelectContent>{activeProjects.map((project) => <SelectItem key={project.id} value={project.id}>{project.title}{linkedProjectIds.has(project.id) ? "（已加入）" : ""}</SelectItem>)}</SelectContent></Select></div>
          <Button className="min-h-11" onClick={onAddToProject} disabled={!selectedProjectId || selectedProjectAlreadyContainsPaper || addToProjectMutation.isPending}>{addToProjectMutation.isPending ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}{selectedProjectAlreadyContainsPaper ? "已加入该项目" : "加入项目"}</Button>
          {!activeProjects.length && !projectsQuery.isLoading ? <Button asChild variant="outline" className="min-h-11"><Link to="/library?view=projects">创建研究项目</Link></Button> : null}
        </CardContent>
      </Card>

      {paper.preparation.status === "failed" ? <div className="rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">全文加工失败：{paper.preparation.error_message ?? paper.document?.error ?? "未知错误"}</div> : null}
      {documentReady && paperL1?.status === "failed" ? (
        <div className="rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">
          {"\u68c0\u7d22\u6458\u8981\u751f\u6210\u5931\u8d25\uff1a"}
          {paperL1.error_message || "\u8bf7\u91cd\u8bd5\u3002"}
        </div>
      ) : null}

      <div className={cn(
        "grid min-h-[620px] gap-4",
        layout === "split" && "xl:h-[calc(100dvh-6rem)] xl:grid-cols-2",
      )}>
        {layout !== "chat" ? (
          <Card className={cn("min-w-0 overflow-hidden", layout === "split" && "xl:h-full xl:min-h-0")}>
            <Tabs value={workspaceTab} onValueChange={(value) => {
              if (value === "source" || value === "summary" || value === "notes") setWorkspaceTab(value)
            }} className={cn("flex h-full min-h-[620px] flex-col", layout === "split" && "xl:min-h-0")}>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b p-3">
                <TabsList>
                  <TabsTrigger value="source"><BookOpen className="size-4" />原文</TabsTrigger>
                  <TabsTrigger value="summary"><Sparkles className="size-4" />概要</TabsTrigger>
                  <TabsTrigger value="notes"><NotebookPen className="size-4" />笔记</TabsTrigger>
                </TabsList>
                {workspaceTab === "source" ? <div className="inline-flex rounded-md border p-0.5">
                  <Button size="sm" className="min-h-11" variant={sourceView === "pdf" ? "secondary" : "ghost"} onClick={() => setSourceView("pdf")}>PDF</Button>
                  <Button size="sm" className="min-h-11" variant={sourceView === "text" ? "secondary" : "ghost"} onClick={() => setSourceView("text")} disabled={!documentReady}>解析文本</Button>
                </div> : null}
              </div>
              <TabsContent value="source" className="mt-0 min-h-0 flex-1 overflow-auto overscroll-contain p-0 [scrollbar-gutter:stable]">
                {workspaceTab === "source" && sourceView === "pdf" && pdfUrl ? <iframe title={paper.title} src={pdfUrl} className="h-full min-h-[560px] w-full bg-muted" /> : documentReady ? <div className="p-5">{hasEvidenceTarget ? sectionsQuery.isLoading ? <p className="mb-4 text-sm text-muted-foreground" aria-live="polite">正在定位 Citation Evidence…</p> : sectionsQuery.isError ? <p className="mb-4 text-sm text-destructive" role="alert">Evidence 定位失败；未用全文缓存伪装定位结果。</p> : evidenceSection ? <section ref={evidenceRef} tabIndex={-1} className="mb-5 min-w-0 rounded-xl border border-primary/35 bg-primary/5 p-4 outline-none focus-visible:ring-2 focus-visible:ring-ring" aria-label="Citation Evidence 定位" role="status"><p className="text-xs font-semibold text-primary">Citation Evidence · Section {evidenceSection.section_id}</p><h2 className="mt-1 break-words text-sm font-semibold [overflow-wrap:anywhere]">{evidenceSection.section_id}</h2><blockquote className="mt-3 whitespace-pre-wrap break-words text-sm leading-6 [overflow-wrap:anywhere]"><mark className="rounded bg-[var(--status-waiting-bg)] px-0.5 text-foreground">{evidenceSection.content}</mark></blockquote></section> : <p className="mb-4 text-sm text-destructive" role="alert">当前论文中不存在该 Evidence Section。</p> : null}<MarkdownBlock content={paper.document?.content_markdown ?? ""} className="max-w-none" /></div> : <AppEmptyState title={paper.preparation.status === "failed" ? "全文加工失败" : paper.preparation.status === "not_queued" ? "暂无可用全文" : "全文正在后台准备"} description={paper.preparation.status === "failed" ? "可点击顶部按钮重试。" : paper.preparation.status === "not_queued" ? paper.pdf.source_available ? "尚未加入加工队列，可点击顶部按钮开始。" : "当前论文没有可用 PDF 来源。" : "导入后会自动下载、解析并建立索引，无需停留在本页。"} />}
              </TabsContent>
              <TabsContent value="summary" className="mt-0 min-h-0 flex-1 overflow-auto overscroll-contain p-5 [scrollbar-gutter:stable]">
                {currentSummary ? <div className="grid gap-4"><div className="text-xs text-muted-foreground">{currentSummary.model} · {formatLocalDateTime(currentSummary.created_at)}</div><MarkdownBlock content={currentSummary.content} className="max-w-none" /></div> : <AppEmptyState title="还没有全文概要" description={documentReady ? "点击顶部“生成概要”。" : "请先完成论文全文解析。"} />}
              </TabsContent>
              <TabsContent value="notes" className="mt-0 min-h-0 flex-1 overflow-auto overscroll-contain p-5 [scrollbar-gutter:stable]">
                <div className="mx-auto grid max-w-3xl gap-5">
                  <form className="grid gap-3" onSubmit={onSubmitNote}>
                    <div className="grid gap-2"><Label htmlFor="paper-note">阅读笔记</Label><Textarea id="paper-note" className="min-h-32" value={note} onChange={(event) => setNote(event.target.value)} placeholder="记录方法、实验、疑问或对比点…" /></div>
                    <div className="grid gap-2"><Label htmlFor="paper-comment">标签或评论</Label><Input id="paper-comment" value={comment} onChange={(event) => setComment(event.target.value)} placeholder="可选" /></div>
                    <Button className="w-fit" disabled={busy || !note.trim()}>{addNoteMutation.isPending ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}保存笔记</Button>
                  </form>
                  <div className="grid gap-2">{(paper.notes ?? []).map((item) => <article key={item.id} className="rounded-lg border bg-background p-3"><p className="text-sm leading-6">{item.note}</p>{item.comment ? <span className="mt-1 block text-xs text-muted-foreground">{item.comment}</span> : null}</article>)}{!paper.notes?.length ? <AppEmptyState title="暂无笔记" /> : null}</div>
                </div>
              </TabsContent>
            </Tabs>
          </Card>
        ) : null}

        {layout !== "reading" ? <PaperChat paperId={paper.id} enabled={documentReady} /> : null}
      </div>
    </section>
  )
}
