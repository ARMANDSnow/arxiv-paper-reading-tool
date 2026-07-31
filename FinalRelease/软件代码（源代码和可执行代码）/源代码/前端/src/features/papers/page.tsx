import { ArrowLeft, CheckSquare2, Filter, Loader2, RefreshCw, Search, Upload } from "lucide-react"
import { ChangeEvent, FormEvent, useEffect, useMemo, useRef, useState } from "react"
import { Link, useSearchParams } from "react-router"
import { toast } from "sonner"
import { PageHeader } from "@/components/common/page-header"
import { LoadingState } from "@/components/common/loading-state"
import { AppEmptyState } from "@/components/common/empty-state"
import { PaperCard } from "@/components/papers/paper-card"
import { PaperTable } from "@/components/papers/paper-table"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { defaultCategories, uniqueValues } from "@/lib/format"
import {
  PaperFilters,
  useAddResearchProjectItemsMutation,
  useFavoriteMutation,
  useIngestArxivMutation,
  useIngestSourceMutation,
  usePapersQuery,
  useResearchProjectItemsQuery,
  useResearchProjectQuery,
  useUploadPaperMutation,
} from "@/lib/query-hooks"
import type { Paper } from "@/types"

function filtersFromParams(searchParams: URLSearchParams): PaperFilters {
  return {
    q: searchParams.get("q") ?? "",
    category: searchParams.get("category") ?? "",
    concept: searchParams.get("concept") ?? "",
    favorite: searchParams.get("favorite") === "true",
    limit: 80,
  }
}

const SOURCE_INGEST_MAX_RESULTS = 50

export function PapersPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const targetProjectId = searchParams.get("project_id") ?? ""
  const filters = filtersFromParams(searchParams)
  const [q, setQ] = useState(filters.q ?? "")
  const [category, setCategory] = useState(filters.category ?? "")
  const [concept, setConcept] = useState(filters.concept ?? "")
  const [favoriteOnly, setFavoriteOnly] = useState(Boolean(filters.favorite))
  const [source, setSource] = useState<"arxiv" | "usenix" | "sigops">("arxiv")
  const [venue, setVenue] = useState("osdi")
  const [year, setYear] = useState(String(new Date().getFullYear()))
  const [uploadVisibility, setUploadVisibility] = useState<"private" | "public">("private")
  const [selectedPaperIds, setSelectedPaperIds] = useState<Set<number>>(() => new Set())
  const fileInputRef = useRef<HTMLInputElement>(null)
  const selectAllRef = useRef<HTMLInputElement>(null)

  const papersQuery = usePapersQuery(filters)
  const targetProjectQuery = useResearchProjectQuery(targetProjectId)
  const targetProjectItemsQuery = useResearchProjectItemsQuery(targetProjectId)
  const batchAddMutation = useAddResearchProjectItemsMutation(targetProjectId)
  const ingestMutation = useIngestArxivMutation()
  const sourceIngestMutation = useIngestSourceMutation()
  const uploadMutation = useUploadPaperMutation()
  const favoriteMutation = useFavoriteMutation()
  const papers = useMemo(() => papersQuery.data ?? [], [papersQuery.data])
  const existingPaperIds = useMemo(
    () => new Set((targetProjectItemsQuery.data ?? []).flatMap((item) => item.paper_id ? [item.paper_id] : [])),
    [targetProjectItemsQuery.data],
  )
  const selectablePaperIds = useMemo(
    () => papers.map((paper) => paper.id).filter((paperId) => !existingPaperIds.has(paperId)),
    [existingPaperIds, papers],
  )
  const allCurrentSelected = selectablePaperIds.length > 0 && selectablePaperIds.every((paperId) => selectedPaperIds.has(paperId))
  const someCurrentSelected = selectablePaperIds.some((paperId) => selectedPaperIds.has(paperId))
  const projectSelectionDisabled = targetProjectQuery.isLoading || targetProjectItemsQuery.isLoading || targetProjectQuery.data?.status !== "active"

  useEffect(() => {
    setQ(filters.q ?? "")
    setCategory(filters.category ?? "")
    setConcept(filters.concept ?? "")
    setFavoriteOnly(Boolean(filters.favorite))
  }, [filters.q, filters.category, filters.concept, filters.favorite])

  useEffect(() => {
    const selectable = new Set(selectablePaperIds)
    setSelectedPaperIds((current) => {
      const next = new Set([...current].filter((paperId) => selectable.has(paperId)))
      if (next.size === current.size && [...next].every((paperId) => current.has(paperId))) return current
      return next
    })
  }, [selectablePaperIds])

  useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = someCurrentSelected && !allCurrentSelected
  }, [allCurrentSelected, someCurrentSelected])

  useEffect(() => {
    setSelectedPaperIds(new Set())
  }, [targetProjectId])

  const categories = useMemo(
    () => uniqueValues([...papers.flatMap((paper) => paper.categories), ...defaultCategories]).slice(0, 12),
    [papers]
  )

  const activeFilters = [
    filters.q && `关键词：${filters.q}`,
    filters.category && `分类：${filters.category}`,
    filters.concept && `概念：${filters.concept}`,
    filters.favorite && "仅收藏",
  ].filter((item): item is string => Boolean(item))

  const applyFilters = (event?: FormEvent) => {
    event?.preventDefault()
    const next = new URLSearchParams()
    if (q.trim()) next.set("q", q.trim())
    if (category) next.set("category", category)
    if (concept.trim()) next.set("concept", concept.trim())
    if (favoriteOnly) next.set("favorite", "true")
    if (targetProjectId) next.set("project_id", targetProjectId)
    setSearchParams(next)
  }

  const resetFilters = () => {
    setQ("")
    setCategory("")
    setConcept("")
    setFavoriteOnly(false)
    const next = new URLSearchParams()
    if (targetProjectId) next.set("project_id", targetProjectId)
    setSearchParams(next)
  }

  const onIngest = async () => {
    const keywords = q.trim() ? q.trim().split(/\s+/).filter(Boolean) : ["RAG"]
    try {
      const result = source === "arxiv"
        ? await ingestMutation.mutateAsync({ categories: category ? [category] : [], keywords, max_results: 8 })
        : await sourceIngestMutation.mutateAsync({
            source,
            venue: venue.trim() || (source === "usenix" ? "osdi" : "sosp"),
            year: Number(year) || new Date().getFullYear(),
            max_results: SOURCE_INGEST_MAX_RESULTS,
          })
      toast.success(`已导入 ${result.count} 篇论文，其中 ${result.queued_count} 篇已进入后台加工。`)
    } catch (error) {
      const message = error instanceof Error ? error.message : "论文导入失败，请稍后重试。"
      toast.warning(message)
    }
  }

  const onSourceChange = (value: "arxiv" | "usenix" | "sigops") => {
    setSource(value)
    if (value === "usenix") setVenue("osdi")
    if (value === "sigops") setVenue("sosp")
  }

  const onUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return
    try {
      const paper = await uploadMutation.mutateAsync({
        file,
        year: Number(year) || new Date().getFullYear(),
        visibility: uploadVisibility,
      })
      toast.success(`已${uploadVisibility === "private" ? "私有" : "公开"}上传《${paper.title}》，后台将自动解析全文。`)
    } catch {
      toast.error("PDF 上传或读取失败，请确认文件未加密且不超过 30 MB。")
    } finally {
      event.target.value = ""
    }
  }

  const onFavorite = async (paper: Paper) => {
    try {
      await favoriteMutation.mutateAsync({ paperId: paper.id, favorite: !paper.is_favorite })
      toast.success(paper.is_favorite ? "已取消收藏。" : "已收藏论文。")
    } catch {
      toast.error("收藏状态更新失败，请稍后重试。")
    }
  }

  const toggleProjectSelection = (paperId: number) => {
    if (projectSelectionDisabled || existingPaperIds.has(paperId)) return
    setSelectedPaperIds((current) => {
      const next = new Set(current)
      if (next.has(paperId)) next.delete(paperId)
      else next.add(paperId)
      return next
    })
  }

  const toggleSelectAll = () => {
    if (projectSelectionDisabled) return
    setSelectedPaperIds(allCurrentSelected ? new Set() : new Set(selectablePaperIds))
  }

  const addSelectedToProject = async () => {
    const paperIds = [...selectedPaperIds]
    if (!paperIds.length) return
    try {
      const result = await batchAddMutation.mutateAsync(paperIds)
      setSelectedPaperIds(new Set())
      const summary = `新增 ${result.added_paper_ids.length} 篇，已存在 ${result.existing_paper_ids.length} 篇`
      if (result.failed.length) toast.warning(`${summary}，失败 ${result.failed.length} 篇。`)
      else toast.success(`${summary}。`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "批量添加论文失败。")
    }
  }

  const detailHref = (paper: Paper) => targetProjectId
    ? `/papers/${paper.id}?project_id=${encodeURIComponent(targetProjectId)}`
    : `/papers/${paper.id}`

  return (
    <section className="grid gap-5">
      <PageHeader
        eyebrow="论文自动导入与管理"
        title="论文库"
        description="以标题、作者、摘要、分类和概念标签检索论文，并进入详情页继续阅读。"
        actions={
          <div className="flex flex-wrap gap-2">
            <input ref={fileInputRef} type="file" accept="application/pdf,.pdf" className="hidden" onChange={onUpload} />
            <Select value={uploadVisibility} onValueChange={(value) => setUploadVisibility(value as "private" | "public")}>
              <SelectTrigger className="h-11 w-[132px]" aria-label="上传可见性">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="private">私有上传</SelectItem>
                <SelectItem value="public">公开上传</SelectItem>
              </SelectContent>
            </Select>
            <Button variant="outline" className="h-11" onClick={() => fileInputRef.current?.click()} disabled={uploadMutation.isPending}>
              {uploadMutation.isPending ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />}
              上传 PDF
            </Button>
            <Button className="h-11" onClick={onIngest} disabled={ingestMutation.isPending || sourceIngestMutation.isPending || papersQuery.isFetching}>
              {ingestMutation.isPending || sourceIngestMutation.isPending ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
              导入来源论文
            </Button>
          </div>
        }
      />

      {targetProjectId ? targetProjectQuery.isLoading ? (
        <LoadingState label="正在读取目标研究项目" />
      ) : targetProjectQuery.isError || !targetProjectQuery.data ? (
        <Alert variant="destructive"><AlertTitle>无法打开目标研究项目</AlertTitle><AlertDescription>项目可能不存在或已无权访问，请返回研究项目重新进入。</AlertDescription></Alert>
      ) : targetProjectQuery.data.status !== "active" ? (
        <Alert variant="destructive"><AlertTitle>研究项目已归档</AlertTitle><AlertDescription>归档项目为只读状态，恢复项目后才能继续添加论文。</AlertDescription></Alert>
      ) : (
        <Card className="border-primary/40 bg-primary/5">
          <CardContent className="flex flex-wrap items-center gap-3 p-4">
            <div className="min-w-0 flex-1"><p className="text-sm text-muted-foreground">正在添加论文到</p><p className="break-words font-semibold">{targetProjectQuery.data.title}</p></div>
            <label className="inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-md border bg-background px-3 text-sm"><input ref={selectAllRef} type="checkbox" className="size-4 accent-primary" checked={allCurrentSelected} disabled={projectSelectionDisabled || selectablePaperIds.length === 0} onChange={toggleSelectAll} /><span>全选当前结果</span></label>
            <span className="text-sm text-muted-foreground" aria-live="polite">已选择 {selectedPaperIds.size} 篇</span>
            <Button className="min-h-11" disabled={projectSelectionDisabled || selectedPaperIds.size === 0 || batchAddMutation.isPending} onClick={addSelectedToProject}>{batchAddMutation.isPending ? <Loader2 className="size-4 animate-spin" /> : <CheckSquare2 className="size-4" />}加入项目</Button>
            <Button asChild variant="outline" className="min-h-11"><Link to={`/library/projects/${encodeURIComponent(targetProjectId)}`}><ArrowLeft className="size-4" />返回项目</Link></Button>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardContent className="p-4">
          <form className="grid gap-3 xl:grid-cols-[minmax(220px,1fr)_160px_150px_150px_100px_auto]" onSubmit={applyFilters} aria-label="论文检索筛选">
            <div className="grid gap-2 xl:col-auto">
              <Label htmlFor="paper-q">搜索</Label>
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  id="paper-q"
                  className="h-11 pl-9"
                  value={q}
                  onChange={(event) => setQ(event.target.value)}
                  placeholder="标题、作者、摘要、关键词"
                />
              </div>
            </div>

            <div className="grid gap-2">
              <Label htmlFor="paper-category">分类</Label>
              <Select value={category || "all"} onValueChange={(value) => setCategory(value === "all" ? "" : value)}>
                <SelectTrigger id="paper-category" className="h-11 w-full">
                  <SelectValue placeholder="全部分类" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部分类</SelectItem>
                  {categories.map((item) => (
                    <SelectItem key={item} value={item}>
                      {item}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="grid gap-2">
              <Label htmlFor="ingest-source">导入来源</Label>
              <Select value={source} onValueChange={(value) => onSourceChange(value as "arxiv" | "usenix" | "sigops")}>
                <SelectTrigger id="ingest-source" className="h-11 w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="arxiv">arXiv</SelectItem>
                  <SelectItem value="usenix">USENIX</SelectItem>
                  <SelectItem value="sigops">SIGOPS / SOSP</SelectItem>
                </SelectContent>
              </Select>
            </div>

            {source !== "arxiv" ? (
              <>
                <div className="grid gap-2">
                  <Label htmlFor="ingest-venue">会议</Label>
                  <Input id="ingest-venue" className="h-11" value={venue} onChange={(event) => setVenue(event.target.value)} placeholder={source === "usenix" ? "osdi 或 atc" : "sosp"} />
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="ingest-year">年份</Label>
                  <Input id="ingest-year" className="h-11" inputMode="numeric" value={year} onChange={(event) => setYear(event.target.value)} />
                </div>
              </>
            ) : <div className="hidden xl:block" />}

            <div className="grid gap-2">
              <Label htmlFor="paper-concept">概念</Label>
              <Input
                id="paper-concept"
                className="h-11"
                value={concept}
                onChange={(event) => setConcept(event.target.value)}
                placeholder="概念标签"
              />
            </div>

            <div className="flex min-h-11 items-end gap-2 xl:pt-7">
              <Switch id="favorite-only" checked={favoriteOnly} onCheckedChange={setFavoriteOnly} />
              <Label htmlFor="favorite-only" className="pb-2 text-sm font-medium">
                仅收藏
              </Label>
            </div>

            <div className="flex items-end gap-2">
              <Button type="submit" variant="outline" className="h-11" disabled={papersQuery.isFetching}>
                {papersQuery.isFetching ? <Loader2 className="size-4 animate-spin" /> : <Filter className="size-4" />}
                检索
              </Button>
              <Button type="button" variant="ghost" className="h-11" onClick={resetFilters}>
                重置
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <div className="flex flex-col gap-2 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
        <span className="font-semibold text-foreground">{papersQuery.isFetching ? "正在检索" : `显示 ${papers.length} 篇论文`}</span>
        <div className="flex flex-wrap gap-1.5">
          {activeFilters.length ? (
            activeFilters.map((item) => (
              <Badge key={item} variant="secondary" className="rounded-full">
                {item}
              </Badge>
            ))
          ) : (
            <Badge variant="secondary" className="rounded-full">
              全部论文
            </Badge>
          )}
        </div>
      </div>

      {papersQuery.isError ? (
        <Alert variant="destructive">
          <AlertTitle>论文检索失败</AlertTitle>
          <AlertDescription>请稍后重试，或确认后端服务是否运行。</AlertDescription>
        </Alert>
      ) : null}

      {papersQuery.isLoading ? (
        <LoadingState label="正在加载论文列表" skeleton />
      ) : papers.length ? (
        <>
          <div className="hidden lg:block" aria-busy={papersQuery.isFetching}>
            <PaperTable
              papers={papers}
              onFavorite={onFavorite}
              favoriteBusy={favoriteMutation.isPending}
              detailHref={detailHref}
              selectedPaperIds={targetProjectId ? selectedPaperIds : undefined}
              existingPaperIds={targetProjectId ? existingPaperIds : undefined}
              onToggleProjectSelection={targetProjectId ? toggleProjectSelection : undefined}
              projectSelectionDisabled={projectSelectionDisabled}
            />
          </div>
          <div className="grid gap-3 lg:hidden" aria-busy={papersQuery.isFetching}>
            {papers.map((paper) => (
              <PaperCard
                key={paper.id}
                paper={paper}
                onFavorite={onFavorite}
                favoriteBusy={favoriteMutation.isPending}
                detailHref={detailHref(paper)}
                projectSelection={targetProjectId ? {
                  selected: selectedPaperIds.has(paper.id),
                  alreadyAdded: existingPaperIds.has(paper.id),
                  disabled: projectSelectionDisabled,
                  onToggle: () => toggleProjectSelection(paper.id),
                } : undefined}
              />
            ))}
          </div>
        </>
      ) : (
        <AppEmptyState
          title="没有匹配的论文"
          description="尝试减少筛选条件，或同步新的 arXiv 论文。"
          action={
            <Button variant="outline" className="h-11" onClick={resetFilters}>
              清空筛选
            </Button>
          }
        />
      )}
    </section>
  )
}
