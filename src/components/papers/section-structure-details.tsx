import type { PaperSectionStructure } from "@/types"

function structureMessage(structure: PaperSectionStructure): string {
  if (structure.status === "structured") {
    return `已识别 ${structure.section_count} 个章节。`
  }
  if (structure.status === "page_fallback") {
    return `按页解析，共 ${structure.section_count} 页；适合阅读，但精确原文引用可能不稳定。`
  }
  return "全文尚未解析完成。"
}

export function SectionStructureDetails({
  structure,
}: {
  structure?: PaperSectionStructure
}) {
  if (!structure) return null

  return (
    <details className="text-xs text-muted-foreground">
      <summary className="cursor-pointer select-none hover:text-foreground">
        全文处理详情
      </summary>
      <p className="mt-1 leading-5">{structureMessage(structure)}</p>
    </details>
  )
}
