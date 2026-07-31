function parseServerDate(value: string) {
  const trimmed = value.trim()
  if (!trimmed) return null
  const normalized = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(trimmed)
    ? `${trimmed.replace(" ", "T")}Z`
    : trimmed
  const date = new Date(normalized)
  return Number.isNaN(date.getTime()) ? null : date
}

/** 论文发布时间：arxiv 显示完整日期，usenix/sigops/upload 只显示年份 */
export function formatPublishedAt(publishedAt: string, source?: string) {
  if (!publishedAt) return publishedAt
  if (source === "usenix" || source === "sigops" || source === "upload") {
    return publishedAt.slice(0, 4)
  }
  return publishedAt
}

export function formatLocalDateTime(value: string) {
  const date = parseServerDate(value)
  if (!date) return value
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date)
}
