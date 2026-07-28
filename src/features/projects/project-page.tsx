import { useEffect, useState, type FormEvent } from "react"
import { Archive, ArrowDown, ArrowLeft, ArrowUp, FileText, FolderArchive, Loader2, Save, Trash2 } from "lucide-react"
import { Link, Navigate, useNavigate, useParams } from "react-router"
import { toast } from "sonner"
import { AppEmptyState } from "@/components/common/empty-state"
import { LoadingState } from "@/components/common/loading-state"
import { Badge } from "@/components/ui/badge"
import { AlertDialog, AlertDialogActionButton, AlertDialogCancelButton, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger } from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { formatLocalDateTime } from "@/lib/date-time"
import {
  useDeleteResearchProjectMutation,
  useRemoveResearchProjectItemMutation, useReorderResearchProjectItemsMutation,
  useResearchProjectItemsQuery, useResearchProjectQuery,
  useSetResearchProjectArchivedMutation,
  useUpdateResearchProjectMutation,
} from "@/lib/query-hooks"
import type { ResearchProjectItem } from "@/types"

export function ResearchProjectPage() {
  const { projectId = "" } = useParams()
  const navigate = useNavigate()
  const projectQuery = useResearchProjectQuery(projectId)
  const itemsQuery = useResearchProjectItemsQuery(projectId)
  const update = useUpdateResearchProjectMutation(projectId)
  const archived = useSetResearchProjectArchivedMutation(projectId)
  const removeProject = useDeleteResearchProjectMutation()
  const removeItem = useRemoveResearchProjectItemMutation(projectId)
  const reorder = useReorderResearchProjectItemsMutation(projectId)
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState("")
  const [description, setDescription] = useState("")
  const project = projectQuery.data

  useEffect(() => { if (project) { setTitle(project.title); setDescription(project.description) } }, [project])
  if (!projectId) return <Navigate to="/library" replace />
  if (projectQuery.isLoading) return <LoadingState label="正在加载研究项目" skeleton />
  if (projectQuery.isError || !project) return <AppEmptyState title="无法打开研究项目" description="项目可能不存在、已无权访问，或网络暂时不可用。" action={<Button asChild variant="outline" className="min-h-11"><Link to="/library?view=projects">返回项目列表</Link></Button>} />
  const readOnly = project.status === "archived"

  const save = async (event: FormEvent) => {
    event.preventDefault()
    try { await update.mutateAsync({ title: title.trim(), description: description.trim() }); setEditing(false); toast.success("项目已更新。") } catch { toast.error("项目更新失败。") }
  }
  const setArchive = async (value: boolean) => {
    try { await archived.mutateAsync(value); toast.success(value ? "项目已归档，只读历史仍保留。" : "项目已恢复，可继续编辑。") } catch { toast.error("项目状态更新失败。") }
  }

  return <section className="grid min-w-0 gap-5">
    <div className="flex min-w-0 flex-wrap items-start justify-between gap-3">
      <div className="min-w-0"><Button asChild variant="ghost" className="min-h-11 px-2"><Link to="/library?view=projects"><ArrowLeft className="size-4" />返回研究项目</Link></Button><div className="mt-2 flex min-w-0 flex-wrap items-center gap-2"><h1 className="break-words text-2xl font-semibold [overflow-wrap:anywhere]">{project.title}</h1><Badge variant={readOnly ? "outline" : "secondary"}>{readOnly ? "已归档 · 只读" : "进行中"}</Badge></div>{project.description ? <p className="mt-2 max-w-3xl break-words text-sm leading-6 text-muted-foreground">{project.description}</p> : null}</div>
      <div className="flex flex-wrap gap-2">{readOnly ? <Button className="min-h-11" onClick={() => setArchive(false)} disabled={archived.isPending}><FolderArchive className="size-4" />恢复项目</Button> : <><Button variant="outline" className="min-h-11" aria-expanded={editing} aria-controls="project-edit-form" onClick={() => setEditing((value) => !value)}>编辑项目</Button><Button variant="outline" className="min-h-11" onClick={() => setArchive(true)} disabled={archived.isPending}><Archive className="size-4" />归档</Button></>}</div>
    </div>

    {editing && !readOnly ? <form id="project-edit-form" className="grid gap-3 rounded-xl border p-4" onSubmit={save}><div className="grid gap-2"><Label htmlFor="project-title">项目名称</Label><Input id="project-title" className="min-h-11" maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} /></div><div className="grid gap-2"><Label htmlFor="project-description">项目说明</Label><Textarea id="project-description" maxLength={4000} value={description} onChange={(event) => setDescription(event.target.value)} /></div><div className="flex flex-wrap gap-2"><Button className="min-h-11" disabled={!title.trim() || update.isPending}><Save className="size-4" />保存</Button><Button type="button" variant="ghost" className="min-h-11" onClick={() => setEditing(false)}>取消</Button></div></form> : null}

    <ProjectItems items={itemsQuery.data ?? []} loading={itemsQuery.isLoading} readOnly={readOnly} onRemove={(id) => removeItem.mutate(id)} onReorder={(ids) => reorder.mutate(ids)} />

    {readOnly ? <div className="border-t pt-5"><AlertDialog><AlertDialogTrigger asChild><Button variant="destructive" className="min-h-11" disabled={removeProject.isPending}><Trash2 className="size-4" />删除项目记录</Button></AlertDialogTrigger><AlertDialogContent><AlertDialogHeader><AlertDialogTitle>删除这个已归档项目？</AlertDialogTitle><AlertDialogDescription>项目成员会被删除；原始 Run、论文和报告不会被删除。</AlertDialogDescription></AlertDialogHeader><AlertDialogFooter><AlertDialogCancelButton className="min-h-11">取消</AlertDialogCancelButton><AlertDialogActionButton className="min-h-11" onClick={() => removeProject.mutate(projectId, { onSuccess: () => navigate("/library?view=projects"), onError: () => toast.error("项目删除失败。") })}>确认删除</AlertDialogActionButton></AlertDialogFooter></AlertDialogContent></AlertDialog><p className="mt-2 text-xs text-muted-foreground">删除项目不会删除原始 Run、论文、报告、引用或证据。</p></div> : null}
  </section>
}

function ProjectItems({ items, loading, readOnly, onRemove, onReorder }: { items: ResearchProjectItem[]; loading: boolean; readOnly: boolean; onRemove: (id: string) => void; onReorder: (ids: string[]) => void }) {
  if (loading) return <LoadingState label="正在读取项目资料" />
  const move = (index: number, offset: number) => { const next = [...items]; const target = index + offset; if (target < 0 || target >= next.length) return; [next[index], next[target]] = [next[target], next[index]]; onReorder(next.map((item) => item.id)) }
  const href = (item: ResearchProjectItem) => item.item_type === "run" && item.run_id ? `/runs/${item.run_id}` : item.item_type === "paper" && item.paper_id ? `/papers/${item.paper_id}` : item.item_type === "research_report" && item.source_run_id && item.artifact_version ? `/runs/${item.source_run_id}/reports/${item.artifact_version}` : null
  return <section aria-labelledby="project-items-heading"><div className="mb-3 flex flex-wrap items-center justify-between gap-2"><div><h2 id="project-items-heading" className="text-lg font-semibold">论文清单</h2><p className="mt-1 text-sm text-muted-foreground">项目内的有序论文、调研任务和报告集合。</p></div>{!readOnly ? <Button asChild variant="outline" className="min-h-11"><Link to="/papers"><FileText className="size-4" />添加更多论文</Link></Button> : null}</div>
    {items.length ? <div className="grid gap-2">{items.map((item, index) => <article key={item.id} className="flex min-w-0 flex-wrap items-center gap-3 rounded-xl border p-3"><div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-2"><Badge variant="outline">{item.item_type === "run" ? "调研任务" : item.item_type === "paper" ? "论文" : `报告 v${item.artifact_version}`}</Badge><span className="text-xs text-muted-foreground">{item.dependency_status === "current" ? "当前有效" : item.dependency_status === "stale" ? "内容已更新" : "不可访问"}</span></div>{item.dependency_status === "inaccessible" ? <p className="mt-2 text-sm text-muted-foreground">当前权限下只保留安全占位，不显示标题或摘要。</p> : <>{href(item) ? <Link to={href(item)!} className="mt-2 block break-words font-medium underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [overflow-wrap:anywhere]">{item.title || "未命名资料"}</Link> : <h3 className="mt-2 break-words font-medium [overflow-wrap:anywhere]">{item.title || "未命名资料"}</h3>}{item.subtitle ? <p className="mt-1 break-words text-sm text-muted-foreground">{item.subtitle}</p> : null}</>}</div>{!readOnly ? <div className="flex gap-1"><Button size="icon" variant="ghost" className="size-11" aria-label="上移" disabled={index === 0} onClick={() => move(index, -1)}><ArrowUp className="size-4" /></Button><Button size="icon" variant="ghost" className="size-11" aria-label="下移" disabled={index === items.length - 1} onClick={() => move(index, 1)}><ArrowDown className="size-4" /></Button><Button size="icon" variant="ghost" className="size-11" aria-label="移出项目" onClick={() => onRemove(item.id)}><Trash2 className="size-4" /></Button></div> : null}</article>)}</div> : <AppEmptyState title="项目还没有资料" description="从调研任务、论文或固定报告版本加入资料。" />}
  </section>
}
