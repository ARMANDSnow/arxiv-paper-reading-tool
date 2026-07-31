import { BookOpen, Clock3, FileText, Star } from "lucide-react"
import { Link } from "react-router"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { PreparationBadge } from "@/components/common/status-badge"
import { SectionStructureDetails } from "@/components/papers/section-structure-details"
import { uniqueValues } from "@/lib/format"
import { formatPublishedAt } from "@/lib/date-time"
import { cn } from "@/lib/utils"
import type { Paper } from "@/types"

type PaperCardProps = {
  paper: Paper
  compact?: boolean
  onFavorite?: (paper: Paper) => void
  favoriteBusy?: boolean
  detailHref?: string
  projectSelection?: {
    selected: boolean
    alreadyAdded: boolean
    disabled?: boolean
    onToggle: () => void
  }
}

export function PaperCard({ paper, compact = false, onFavorite, favoriteBusy = false, detailHref, projectSelection }: PaperCardProps) {
  const categories = uniqueValues(paper.categories).slice(0, compact ? 3 : 5)
  const paperHref = detailHref ?? `/papers/${paper.id}`

  return (
    <article
      className={cn(
        "grid gap-4 rounded-lg border bg-card p-4 text-card-foreground shadow-sm transition-colors hover:border-primary/40 hover:bg-accent/30",
        !compact && "lg:grid-cols-[minmax(0,1fr)_auto]"
      )}
    >
      <div className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          {projectSelection ? <label className={cn("inline-flex min-h-11 items-center gap-2 rounded-md border px-3 text-sm", projectSelection.alreadyAdded || projectSelection.disabled ? "cursor-not-allowed text-muted-foreground" : "cursor-pointer hover:bg-accent")}><input type="checkbox" className="size-4 accent-primary" checked={projectSelection.selected} disabled={projectSelection.alreadyAdded || projectSelection.disabled} onChange={projectSelection.onToggle} aria-label={projectSelection.alreadyAdded ? `${paper.title} 已加入项目` : `选择 ${paper.title}`} /><span>{projectSelection.alreadyAdded ? "已加入项目" : "选择"}</span></label> : null}
          <Badge className="h-6 rounded-full bg-primary/10 px-2 text-xs font-semibold text-primary hover:bg-primary/10">
            {paper.primary_category}
          </Badge>
          <PreparationBadge status={paper.preparation.status} />
        </div>

        <div className="space-y-2">
          <h2 className="text-base font-semibold leading-6 text-foreground">
            <Link className="rounded-sm hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" to={paperHref}>
              {paper.title}
            </Link>
          </h2>
          <p className={cn("text-sm leading-6 text-muted-foreground", compact ? "line-clamp-2" : "line-clamp-3")}>
            {paper.abstract}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-foreground">
          <span className="inline-flex min-w-0 items-center gap-1">
            <BookOpen className="size-3.5" />
            <span className="truncate">{paper.authors.slice(0, 3).join("、")}</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <Clock3 className="size-3.5" />
            {formatPublishedAt(paper.published_at, paper.source)}
          </span>
          <span className="inline-flex items-center gap-1">
            <FileText className="size-3.5" />
            {paper.venue ?? paper.source ?? "arXiv"} · {paper.source_id}
          </span>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {categories.map((category) => (
            <Badge key={`${paper.id}-${category}`} variant="secondary" className="rounded-full px-2 text-xs">
              {category}
            </Badge>
          ))}
        </div>

        <SectionStructureDetails structure={paper.section_structure} />
      </div>

      <div className="flex items-start gap-2 lg:justify-end">
        {onFavorite ? (
          <Button
            aria-label={paper.is_favorite ? "取消收藏" : "收藏"}
            aria-pressed={paper.is_favorite}
            variant={paper.is_favorite ? "secondary" : "outline"}
            size="icon"
            className="size-11"
            onClick={() => onFavorite(paper)}
            disabled={favoriteBusy}
          >
            <Star className={cn("size-4", paper.is_favorite && "fill-[var(--chart-2)] text-[var(--chart-2)]")} />
          </Button>
        ) : null}
        <Button asChild variant="outline" className="h-11">
          <Link to={paperHref}>阅读</Link>
        </Button>
      </div>
    </article>
  )
}
