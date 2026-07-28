import type { Paper } from "@/types"

export const defaultCategories = ["cs.AI", "cs.CL", "cs.LG", "cs.IR"]

export function statusText(status: Paper["processing_status"]) {
  return status === "processed" ? "已解析" : status === "pending" ? "待处理" : "失败"
}

export function uniqueValues(values: string[]) {
  return Array.from(new Set(values.filter(Boolean)))
}

