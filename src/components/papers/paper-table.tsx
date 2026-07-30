import { Star } from "lucide-react"
import { Link } from "react-router"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { PreparationBadge } from "@/components/common/status-badge"
import { SectionStructureDetails } from "@/components/papers/section-structure-details"
import { formatPublishedAt } from "@/lib/date-time"
import { cn } from "@/lib/utils"
import type { Paper } from "@/types"

type PaperTableProps = {
  papers: Paper[]
  onFavorite: (paper: Paper) => void
  favoriteBusy?: boolean
  detailHref?: (paper: Paper) => string
  selectedPaperIds?: ReadonlySet<number>
  existingPaperIds?: ReadonlySet<number>
  onToggleProjectSelection?: (paperId: number) => void
  projectSelectionDisabled?: boolean
}

export function PaperTable({ papers, onFavorite, favoriteBusy = false, detailHref, selectedPaperIds, existingPaperIds, onToggleProjectSelection, projectSelectionDisabled = false }: PaperTableProps) {
  const projectSelectionEnabled = Boolean(onToggleProjectSelection)
  return (
    <div className="min-w-0 overflow-hidden rounded-lg border bg-card">
      <Table className="table-fixed">
        <TableHeader>
          <TableRow>
            {projectSelectionEnabled ? <TableHead className="w-16">选择</TableHead> : null}
            <TableHead className="w-[46%]">论文</TableHead>
            <TableHead>分类</TableHead>
            <TableHead>状态</TableHead>
            <TableHead>发布时间</TableHead>
            <TableHead className="text-right">操作</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {papers.map((paper) => (
            <TableRow key={paper.id} className="min-h-12">
              {projectSelectionEnabled ? <TableCell><input type="checkbox" className="size-4 accent-primary" checked={selectedPaperIds?.has(paper.id) ?? false} disabled={projectSelectionDisabled || (existingPaperIds?.has(paper.id) ?? false)} onChange={() => onToggleProjectSelection?.(paper.id)} aria-label={existingPaperIds?.has(paper.id) ? `${paper.title} 已加入项目` : `选择 ${paper.title}`} /></TableCell> : null}
              <TableCell className="min-w-0 whitespace-normal">
                <div className="min-w-0 space-y-1">
                  <Link
                    to={detailHref?.(paper) ?? `/papers/${paper.id}`}
                    className="line-clamp-2 rounded-sm font-medium text-foreground [overflow-wrap:anywhere] hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {paper.title}
                  </Link>
                  <p className="line-clamp-1 text-xs text-muted-foreground">
                    {paper.authors.slice(0, 4).join("、")} · {paper.venue ?? paper.source ?? "arXiv"} · {paper.source_id}
                  </p>
                </div>
              </TableCell>
              <TableCell>
                <Badge variant="secondary" className="rounded-full">
                  {paper.primary_category}
                </Badge>
              </TableCell>
              <TableCell>
                <div className="flex flex-wrap gap-1">
                  <PreparationBadge status={paper.preparation.status} />
                  {existingPaperIds?.has(paper.id) ? <Badge variant="outline">已加入项目</Badge> : null}
                </div>
                <div className="mt-1">
                  <SectionStructureDetails structure={paper.section_structure} />
                </div>
              </TableCell>
              <TableCell className="text-muted-foreground">{formatPublishedAt(paper.published_at, paper.source)}</TableCell>
              <TableCell>
                <div className="flex justify-end gap-2">
                  <Button
                    aria-label={paper.is_favorite ? "取消收藏" : "收藏"}
                    aria-pressed={paper.is_favorite}
                    variant="ghost"
                    size="icon"
                    className="size-11"
                    onClick={() => onFavorite(paper)}
                    disabled={favoriteBusy}
                  >
                    <Star className={cn("size-4", paper.is_favorite && "fill-[var(--chart-2)] text-[var(--chart-2)]")} />
                  </Button>
                  <Button asChild variant="outline" className="h-11">
                    <Link to={detailHref?.(paper) ?? `/papers/${paper.id}`}>打开</Link>
                  </Button>
                </div>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
