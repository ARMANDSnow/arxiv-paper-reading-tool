import { Loader2, MessageSquarePlus } from "lucide-react"
import { useEffect, useRef } from "react"
import { useSearchParams } from "react-router"
import { toast } from "sonner"
import { ChatThread } from "@/components/chat/chat-thread"
import { Button } from "@/components/ui/button"
import { useCreateGeneralChatThreadMutation, useGeneralChatThreadsQuery } from "@/lib/query-hooks"
import type { ChatRouteMode } from "@/types"

export function ChatPage() {
  const [params, setParams] = useSearchParams()
  const threadsQuery = useGeneralChatThreadsQuery()
  const createThread = useCreateGeneralChatThreadMutation()
  const bootstrapping = useRef(false)

  useEffect(() => {
    if (threadsQuery.isLoading || threadsQuery.isError || threadsQuery.data?.length || bootstrapping.current) return
    bootstrapping.current = true
    createThread.mutate(undefined, {
      onSuccess: (thread) => setParams((current) => { current.set("thread", thread.id); return current }, { replace: true }),
      onError: () => toast.error("通用对话创建失败"),
    })
  }, [createThread, setParams, threadsQuery.data?.length, threadsQuery.isError, threadsQuery.isLoading])

  const requestedThreadId = params.get("thread") ?? ""
  const selected = (threadsQuery.data ?? []).find((thread) => thread.id === requestedThreadId) ?? threadsQuery.data?.[0]
  useEffect(() => {
    if (selected && selected.id !== requestedThreadId) setParams((current) => { current.set("thread", selected.id); return current }, { replace: true })
  }, [requestedThreadId, selected, setParams])

  const initialMode = (params.get("mode") === "deep_research" ? "deep_research" : params.get("mode") === "normal" ? "normal" : "auto") as ChatRouteMode

  return (
    <section className="flex h-[calc(100dvh-4rem)] min-h-[540px] min-w-0 flex-col overflow-hidden bg-card">
      <div className="flex min-h-12 items-center border-b px-3 md:hidden">
        <span className="truncate text-sm font-medium">{selected?.title ?? "PaperWiki Chat"}</span>
      </div>
      {threadsQuery.isLoading || createThread.isPending ? (
        <div className="m-auto inline-flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin motion-reduce:animate-none" />加载对话</div>
      ) : selected ? (
        <ChatThread
          key={selected.id}
          thread={selected}
          emptyTitle="今天想研究什么？"
          emptyDescription="所有模式共用当前对话；深度研究会按需搜索、读取论文或加载 Skill。"
          placeholder="输入问题，Enter 发送…"
          hero
          initialMode={initialMode}
          routingEnabled
          workspaceSelectionEnabled
        />
      ) : (
        <div className="m-auto grid gap-3 text-center"><strong>暂时无法创建对话</strong><Button variant="outline" onClick={() => threadsQuery.refetch()}><MessageSquarePlus className="size-4" />重试</Button></div>
      )}
    </section>
  )
}
