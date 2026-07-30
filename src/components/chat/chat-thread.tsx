import {
  ActionBarPrimitive,
  AssistantRuntimeProvider,
  BranchPickerPrimitive,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  type ChatModelAdapter,
  type ThreadHistoryAdapter,
  type ThreadMessage,
  type ToolCallMessagePartProps,
  useAui,
  useAuiState,
  useLocalRuntime,
} from "@assistant-ui/react"
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown"
import { useQueryClient } from "@tanstack/react-query"
import { useNavigate } from "react-router"
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Edit3,
  GitFork,
  RefreshCw,
  Send,
  Square,
  Wrench,
  X,
} from "lucide-react"
import { createContext, useContext, useMemo, useRef, useState } from "react"
import remarkGfm from "remark-gfm"
import { toast } from "sonner"
import {
  API_BASE,
  addPaperToWorkspace,
  fetchChatMessages,
  updateChatThreadHead,
} from "@/api"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import {
  queryKeys,
  useBuildWorkspaceContextIndexMutation,
  useLatestWorkspaceBuildJobQuery,
  useUpdateChatThreadWorkspaceMutation,
  useWorkspaceContextIndexQuery,
  useWorkspacesQuery,
} from "@/lib/query-hooks"
import { cn } from "@/lib/utils"
import type { ChatContentPart, ChatThread, ChatToolCallPart } from "@/types"

type ChatThreadProps = {
  thread: ChatThread
  emptyTitle: string
  emptyDescription: string
  placeholder: string
  hero?: boolean
  workspaceSelectionEnabled?: boolean
  viewportClassName?: string
}

type ChatScope = {
  threadId: string
  workspaceId?: string | null
}

const ChatScopeContext = createContext<ChatScope | null>(null)

function messageText(message: ThreadMessage): string {
  return message.content
    .filter((part): part is Extract<(typeof message.content)[number], { type: "text" }> => part.type === "text")
    .map((part) => part.text)
    .join("\n")
}

async function responseError(response: Response): Promise<string> {
  const raw = await response.text()
  try {
    const parsed = JSON.parse(raw) as { detail?: string | { message?: string; code?: string } }
    if (typeof parsed.detail === "string") {
      if (parsed.detail === "LLM is not configured. Set LLM_API_KEY and restart the backend.") {
        return "\u6a21\u578b\u5c1a\u672a\u914d\u7f6e\u3002\u8bf7\u5728\u542f\u52a8\u540e\u7aef\u7684\u73af\u5883\u4e2d\u8bbe\u7f6e LLM_API_KEY \u540e\u91cd\u542f\u670d\u52a1\u3002"
      }
      return parsed.detail
    }
    if (parsed.detail?.message) return parsed.detail.message
    return raw || `HTTP ${response.status}`
  } catch {
    return raw || `HTTP ${response.status}`
  }
}

async function* streamChat(
  threadId: string,
  persistedIds: Set<string>,
  options: Parameters<ChatModelAdapter["run"]>[0],
): AsyncGenerator<{ content: ChatContentPart[] }> {
  const messages = options.messages
  const current = messages[messages.length - 1]
  if (!current || current.role !== "user") throw new Error("缺少用户问题")

  const assistantMessageId = options.unstable_assistantMessageId ?? `msg_${crypto.randomUUID()}`
  const regenerate = persistedIds.has(current.id)
  const previous = regenerate ? undefined : messages[messages.length - 2]
  const response = await fetch(`${API_BASE}/api/chat/runs`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    signal: options.abortSignal,
    body: JSON.stringify({
      thread_id: threadId,
      operation: regenerate ? "regenerate" : "append",
      user_message: regenerate
        ? undefined
        : {
            id: current.id,
            parent_id: previous?.id ?? null,
            content: messageText(current),
          },
      parent_message_id: regenerate ? current.id : undefined,
      assistant_message_id: assistantMessageId,
    }),
  })
  if (!response.ok) throw new Error(await responseError(response))
  if (!response.body) throw new Error("浏览器未收到流式响应")

  persistedIds.add(current.id)
  persistedIds.add(assistantMessageId)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""
  let accumulated = ""
  let accumulatedParts: ChatContentPart[] = []

  const upsertToolPart = (part: ChatToolCallPart) => {
    const index = accumulatedParts.findIndex((item) => item.type === "tool-call" && item.toolCallId === part.toolCallId)
    if (index === -1) accumulatedParts.push(part)
    else accumulatedParts[index] = part
  }

  while (true) {
    const { value, done } = await reader.read()
    buffer += decoder.decode(value, { stream: !done })
    const blocks = buffer.split("\n\n")
    buffer = blocks.pop() ?? ""
    for (const block of blocks) {
      const event = block.split("\n").find((line) => line.startsWith("event:"))?.slice(6).trim()
      const raw = block.split("\n").find((line) => line.startsWith("data:"))?.slice(5).trim()
      if (!raw) continue
      const data = JSON.parse(raw) as { delta?: string; message?: string; content?: string; content_parts?: ChatContentPart[]; part?: ChatToolCallPart }
      if (event === "text.delta" && data.delta) {
        accumulated += data.delta
        accumulatedParts = [...accumulatedParts.filter((part) => part.type !== "text"), { type: "text", text: accumulated }]
        yield { content: accumulatedParts }
      } else if ((event === "tool.started" || event === "tool.completed") && data.part) {
        upsertToolPart(data.part)
        yield { content: [...accumulatedParts] }
      } else if (event === "run.failed") {
        throw new Error(data.message || "回答生成失败")
      } else if (event === "message.completed" && data.content !== undefined) {
        accumulated = data.content
        accumulatedParts = data.content_parts ?? [...accumulatedParts.filter((part) => part.type !== "text"), { type: "text", text: accumulated }]
        yield { content: accumulatedParts }
      }
    }
    if (done) break
  }
}

function BranchPicker() {
  const scope = useContext(ChatScopeContext)
  const aui = useAui()

  const persistAfterSwitch = () => {
    if (!scope) return
    window.setTimeout(() => {
      const messages = aui.thread().getState().messages
      const headId = messages[messages.length - 1]?.id
      void updateChatThreadHead(scope.threadId, headId).catch(() => {
        toast.error("分支已切换，但当前分支位置保存失败。")
      })
    }, 0)
  }

  return (
    <BranchPickerPrimitive.Root hideWhenSingleBranch className="inline-flex items-center gap-1 text-xs text-muted-foreground">
      <BranchPickerPrimitive.Previous
        className="rounded p-1 hover:bg-muted disabled:opacity-35 max-md:min-h-11 max-md:min-w-11"
        aria-label="上一个分支"
        onClick={persistAfterSwitch}
      >
        <ChevronLeft className="size-3.5" />
      </BranchPickerPrimitive.Previous>
      <span className="tabular-nums"><BranchPickerPrimitive.Number /> / <BranchPickerPrimitive.Count /></span>
      <BranchPickerPrimitive.Next
        className="rounded p-1 hover:bg-muted disabled:opacity-35 max-md:min-h-11 max-md:min-w-11"
        aria-label="下一个分支"
        onClick={persistAfterSwitch}
      >
        <ChevronRight className="size-3.5" />
      </BranchPickerPrimitive.Next>
    </BranchPickerPrimitive.Root>
  )
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="group mx-auto grid w-full max-w-3xl justify-items-end gap-1 px-3 py-2">
      <div className="max-w-[88%] rounded-2xl rounded-br-md bg-primary px-4 py-3 text-sm leading-6 text-primary-foreground">
        <MessagePrimitive.Parts />
      </div>
      <div className="flex items-center gap-1">
        <BranchPicker />
        <ActionBarPrimitive.Root className="flex items-center gap-1" hideWhenRunning>
          <ActionBarPrimitive.Edit className="rounded p-1 text-muted-foreground hover:bg-muted max-md:min-h-11 max-md:min-w-11" aria-label="编辑并分叉" title="编辑并分叉">
            <Edit3 className="size-3.5" />
          </ActionBarPrimitive.Edit>
          <ActionBarPrimitive.Copy className="rounded p-1 text-muted-foreground hover:bg-muted max-md:min-h-11 max-md:min-w-11" aria-label="复制消息" title="复制消息">
            <MessagePrimitive.If copied><Check className="size-3.5" /></MessagePrimitive.If>
            <MessagePrimitive.If copied={false}><Copy className="size-3.5" /></MessagePrimitive.If>
          </ActionBarPrimitive.Copy>
        </ActionBarPrimitive.Root>
      </div>
    </MessagePrimitive.Root>
  )
}

function toolResultSummary(toolName: string, result: unknown, isError?: boolean): string {
  if (result === undefined) return "正在执行"
  if (!result || typeof result !== "object") return isError ? "工具执行失败" : "工具已完成"
  const value = result as Record<string, unknown>
  if (typeof value.error === "string") return `失败：${value.error}`
  if (toolName === "read_workspace_index") return `L1 · ${typeof value.paper_count === "number" ? `${value.paper_count} 篇论文` : "工作区概览"}`
  if (toolName === "read_paper_index") return `L2 · ${Array.isArray(value.entries) ? `${value.entries.length} 条索引` : "论文索引"}`
  if (typeof value.count === "number") return `返回 ${value.count} 篇论文`
  if (toolName === "list_paper_sections") return `返回 ${Array.isArray(value.sections) ? value.sections.length : 0} 个章节`
  if (toolName === "read_paper_section") return `L3 · ${typeof value.content === "string" ? value.content.length.toLocaleString() : 0} 字符章节`
  if (toolName === "read_abstract") return "摘要已读取"
  if (toolName === "load_skill" && typeof value.name === "string") return `已加载 ${value.name}`
  return isError ? "工具执行失败" : "工具已完成"
}

function contextLevel(toolName: string): "L1" | "L2" | "L3" | null {
  if (toolName === "read_workspace_index") return "L1"
  if (toolName === "read_paper_index") return "L2"
  if (toolName === "read_paper_section") return "L3"
  return null
}

function contextToolLabel(toolName: string): string {
  if (toolName === "read_workspace_index") return "工作区概览"
  if (toolName === "read_paper_index") return "论文索引"
  if (toolName === "read_paper_section") return "原文章节"
  return toolName
}

function ContextTrace() {
  const content = useAuiState((state) => state.message.content)
  const calls = useMemo(
    () => content
      .filter((part): part is ChatToolCallPart => part.type === "tool-call")
      .filter((part) => contextLevel(part.toolName) !== null && part.result !== undefined),
    [content],
  )
  if (!calls.length) return null
  return (
    <details className="mt-3 rounded-lg border bg-muted/35 px-3 py-2 text-xs">
      <summary className="cursor-pointer select-none font-medium text-foreground">上下文依据 · 按需加载</summary>
      <div className="mt-2 grid gap-1.5 text-muted-foreground">
        {calls.map((call) => {
          const level = contextLevel(call.toolName)
          const result = call.result && typeof call.result === "object" ? call.result as Record<string, unknown> : {}
          const failed = call.isError || typeof result.error === "string"
          const title = typeof result.title === "string" ? ` · ${result.title}` : ""
          const section = typeof result.section_id === "string" ? ` · §${result.section_id}` : ""
          return (
            <div key={call.toolCallId} className="flex items-start gap-2">
              <span className="rounded bg-background px-1.5 py-0.5 font-medium text-foreground">{level}</span>
              <span>{contextToolLabel(call.toolName)}{title}{section}：{failed ? "未加载" : "已读取"}</span>
            </div>
          )
        })}
        <div className="pt-1 text-[11px]">仅展示本次回答实际完成的上下文工具调用；未默认加载论文全文。</div>
      </div>
    </details>
  )
}

function ToolCallCard({ toolName, args, result, isError }: ToolCallMessagePartProps) {
  const scope = useContext(ChatScopeContext)
  const queryClient = useQueryClient()
  const [addingPaperId, setAddingPaperId] = useState<number | null>(null)
  const [addedPaperIds, setAddedPaperIds] = useState<Set<number>>(
    () => new Set(),
  )
  const level = contextLevel(toolName)
  const resultRecord = result && typeof result === "object"
    ? result as Record<string, unknown>
    : null
  const argsRecord = args && typeof args === "object"
    ? args as Record<string, unknown>
    : null
  const paperId = typeof resultRecord?.paper_id === "number"
    ? resultRecord.paper_id
    : typeof argsRecord?.paper_id === "number"
      ? argsRecord.paper_id
      : null
  const canAddToWorkspace = resultRecord?.error === "paper_not_in_context_scope"
    && Boolean(scope?.workspaceId)
    && paperId !== null
  const localSearchItems = toolName === "search_papers_from_local"
    && Boolean(scope?.workspaceId)
    && Array.isArray(resultRecord?.items)
    ? resultRecord.items.flatMap((item) => {
      if (!item || typeof item !== "object") return []
      const candidate = item as Record<string, unknown>
      return typeof candidate.paper_id === "number" && typeof candidate.title === "string"
        ? [{ paperId: candidate.paper_id, title: candidate.title }]
        : []
    })
    : []

  async function addToWorkspace(targetPaperId: number) {
    if (!scope?.workspaceId) return
    setAddingPaperId(targetPaperId)
    try {
      const response = await addPaperToWorkspace(
        scope.workspaceId,
        targetPaperId,
      )
      setAddedPaperIds((current) => new Set(current).add(response.paper_id))
      void queryClient.invalidateQueries({
        queryKey: queryKeys.workspaceContextIndex(scope.workspaceId),
      })
      toast.success(
        response.membership_status === "already_present"
          ? "该论文已在当前 Workspace"
          : "论文已加入当前 Workspace，请在 Workspace 卡片重新构建索引",
      )
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : "加入 Workspace 失败",
      )
    } finally {
      setAddingPaperId(null)
    }
  }

  return (
    <div className={`my-2 rounded-xl border px-3 py-2.5 ${isError ? "border-destructive/40 bg-destructive/5" : "bg-muted/45"}`}>
      <div className="flex items-center gap-2 text-xs">
        <Wrench className={`size-3.5 ${isError ? "text-destructive" : "text-primary"}`} />
        {level ? <span className="rounded bg-background px-1.5 py-0.5 font-medium">{level}</span> : null}
        <span className="font-medium">{level ? contextToolLabel(toolName) : toolName}</span>
        <span className="ml-auto text-muted-foreground">{toolResultSummary(toolName, result, isError)}</span>
      </div>
      {Object.keys(args ?? {}).length ? (
        <details className="mt-2 text-xs text-muted-foreground">
          <summary className="cursor-pointer select-none">查看参数</summary>
          <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded bg-background/70 p-2">{JSON.stringify(args, null, 2)}</pre>
        </details>
      ) : null}
      {canAddToWorkspace ? (
        <div className="mt-3 border-t pt-3">
          <p className="mb-2 text-xs text-muted-foreground">
            这篇论文不在当前 Workspace。可先加入多篇论文，再从 Workspace 卡片重新构建索引。
          </p>
          <Button
            size="sm"
            disabled={addingPaperId === paperId || addedPaperIds.has(paperId)}
            onClick={() => void addToWorkspace(paperId)}
          >
            <RefreshCw
              className={
                addingPaperId === paperId
                  ? "size-3.5 animate-spin"
                  : "size-3.5"
              }
            />
            {addingPaperId === paperId
              ? "正在加入…"
              : addedPaperIds.has(paperId)
                ? "已加入"
                : "加入 Workspace"}
          </Button>
        </div>
      ) : null}
      {localSearchItems.length ? (
        <div className="mt-3 grid gap-2 border-t pt-3">
          <p className="text-xs text-muted-foreground">
            以下检索结果不在当前 Workspace，可直接加入：
          </p>
          {localSearchItems.map((item) => (
            <div
              key={item.paperId}
              className="flex flex-wrap items-center justify-between gap-2 rounded border bg-background/60 p-2"
            >
              <span className="min-w-0 flex-1 text-xs font-medium">
                {item.title}
              </span>
              <Button
                size="sm"
                variant="secondary"
                disabled={
                  addingPaperId === item.paperId
                  || addedPaperIds.has(item.paperId)
                }
                onClick={() => void addToWorkspace(item.paperId)}
              >
                <RefreshCw
                  className={
                    addingPaperId === item.paperId
                      ? "size-3.5 animate-spin"
                      : "size-3.5"
                  }
                />
                {addingPaperId === item.paperId
                  ? "正在加入…"
                  : addedPaperIds.has(item.paperId)
                    ? "已加入"
                    : "加入 Workspace"}
              </Button>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  )
}

function ChatMarkdownText() {
  return (
    <MarkdownTextPrimitive
      className="space-y-3 break-words [overflow-wrap:anywhere]"
      remarkPlugins={[remarkGfm]}
      components={{
        ul: ({ children }) => <ul className="list-disc space-y-1 pl-6">{children}</ul>,
        ol: ({ children }) => <ol className="list-decimal space-y-1 pl-6 tabular-nums">{children}</ol>,
        li: ({ children }) => <li className="pl-1">{children}</li>,
        table: ({ children }) => <div className="max-w-full overflow-x-auto rounded-lg border"><table className="w-full min-w-[32rem] border-collapse text-left text-xs">{children}</table></div>,
        thead: ({ children }) => <thead className="bg-muted/70 text-foreground">{children}</thead>,
        th: ({ children }) => <th className="border-b px-3 py-2 font-semibold">{children}</th>,
        td: ({ children }) => <td className="border-b px-3 py-2 align-top">{children}</td>,
      }}
    />
  )
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="group mx-auto grid w-full max-w-3xl gap-2 px-3 py-3">
      <div className="rounded-2xl rounded-bl-md border bg-card px-4 py-3 text-sm leading-7">
        <MessagePrimitive.Parts components={{ Text: ChatMarkdownText, tools: { Fallback: ToolCallCard } }} />
        <MessagePrimitive.Error>
          <span className="text-destructive">生成失败，请检查模型配置或稍后重试。</span>
        </MessagePrimitive.Error>
        <ContextTrace />
      </div>
      <div className="flex items-center gap-1">
        <BranchPicker />
        <ActionBarPrimitive.Root className="flex items-center gap-1" hideWhenRunning>
          <ActionBarPrimitive.Reload className="rounded p-1 text-muted-foreground hover:bg-muted max-md:min-h-11 max-md:min-w-11" aria-label="重新生成一个分支" title="重新生成一个分支">
            <RefreshCw className="size-3.5" />
          </ActionBarPrimitive.Reload>
          <ActionBarPrimitive.Copy className="rounded p-1 text-muted-foreground hover:bg-muted max-md:min-h-11 max-md:min-w-11" aria-label="复制回答" title="复制回答">
            <Copy className="size-3.5" />
          </ActionBarPrimitive.Copy>
        </ActionBarPrimitive.Root>
      </div>
    </MessagePrimitive.Root>
  )
}

function EditComposer() {
  return (
    <MessagePrimitive.Root className="mx-auto w-full max-w-3xl px-3 py-2">
      <ComposerPrimitive.Root className="grid gap-2 rounded-xl border bg-card p-3">
        <ComposerPrimitive.Input className="min-h-24 resize-none bg-transparent text-sm outline-none" />
        <div className="flex justify-end gap-2">
          <ComposerPrimitive.Cancel asChild>
            <Button type="button" size="sm" variant="ghost" className="max-md:min-h-11"><X className="size-4" />取消</Button>
          </ComposerPrimitive.Cancel>
          <ComposerPrimitive.Send asChild>
            <Button type="submit" size="sm" className="max-md:min-h-11"><GitFork className="size-4" />保存为新分支</Button>
          </ComposerPrimitive.Send>
        </div>
      </ComposerPrimitive.Root>
    </MessagePrimitive.Root>
  )
}

function Composer({ placeholder, hero = false, workspaceSelectionEnabled, workspaceId, onWorkspaceChange }: { placeholder: string; hero?: boolean; workspaceSelectionEnabled: boolean; workspaceId?: string | null; onWorkspaceChange: (workspaceId?: string) => void }) {
  const scope = useContext(ChatScopeContext)
  const messageCount = useAuiState((state) => state.thread.messages.length)
  const workspacesQuery = useWorkspacesQuery()
  const updateWorkspace = useUpdateChatThreadWorkspaceMutation()
  const workspaceLocked = messageCount > 0
  const [pendingWorkspaceId, setPendingWorkspaceId] = useState(workspaceId ?? "")

  const selectWorkspace = (value: string) => {
    if (!scope || workspaceLocked) return
    const nextWorkspaceId = value === "none" ? undefined : value
    setPendingWorkspaceId(nextWorkspaceId ?? "")
    updateWorkspace.mutate(
      { threadId: scope.threadId, workspaceId: nextWorkspaceId },
      {
        onSuccess: (thread) => onWorkspaceChange(thread.workspace_id ?? undefined),
        onError: () => {
          setPendingWorkspaceId(workspaceId ?? "")
          toast.error("\u7ed1\u5b9a Workspace \u5931\u8d25")
        },
      },
    )
  }

  return (
    <ComposerPrimitive.Root className={hero ? "mx-auto grid w-full max-w-3xl gap-2 rounded-2xl border bg-card p-3 shadow-lg" : "mx-auto grid w-full max-w-3xl gap-2 rounded-xl border bg-background p-2 shadow-sm"}>
      <ComposerPrimitive.Input
        className={hero
          ? "max-h-64 min-h-28 flex-1 resize-none bg-transparent px-2 py-2 text-base leading-7 outline-none"
          : "max-h-40 min-h-11 w-full resize-none bg-transparent px-2 py-2 text-sm outline-none"}
        placeholder={placeholder}
      />
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          {workspaceSelectionEnabled ? (
            <Select value={pendingWorkspaceId || "none"} onValueChange={selectWorkspace} disabled={workspaceLocked || updateWorkspace.isPending}>
              <SelectTrigger aria-label={"\u7ed1\u5b9a Workspace"} className="min-h-11 min-w-0 max-w-52 rounded-xl bg-background px-2.5">
                <SelectValue placeholder="Workspace" />
              </SelectTrigger>
              <SelectContent position="popper" align="start">
                <SelectItem value="none">{"\u4e0d\u7ed1\u5b9a Workspace"}</SelectItem>
                {(workspacesQuery.data ?? []).map((workspace) => <SelectItem key={workspace.id} value={workspace.id}>{workspace.title}</SelectItem>)}
              </SelectContent>
            </Select>
          ) : null}
        </div>
        <ThreadPrimitive.If running={false}><ComposerPrimitive.Send asChild><Button type="submit" size="icon" className="size-11 shrink-0" aria-label={"\u53d1\u9001"} disabled={updateWorkspace.isPending}><Send className="size-4" /></Button></ComposerPrimitive.Send></ThreadPrimitive.If>
        <ThreadPrimitive.If running><ComposerPrimitive.Cancel asChild><Button type="button" size="icon" variant="destructive" className="size-11 shrink-0" aria-label={"\u505c\u6b62"}><Square className="size-4" /></Button></ComposerPrimitive.Cancel></ThreadPrimitive.If>
      </div>
    </ComposerPrimitive.Root>
  )
}

function WorkspaceL2Notice({ workspaceId }: { workspaceId: string }) {
  const navigate = useNavigate()
  const indexQuery = useWorkspaceContextIndexQuery(workspaceId)
  const buildJobQuery = useLatestWorkspaceBuildJobQuery(workspaceId)
  const buildIndex = useBuildWorkspaceContextIndexMutation(workspaceId)
  const paperIndexes = indexQuery.data?.paper_indexes ?? []
  const missingCount = Math.max(
    0,
    (indexQuery.data?.paper_count ?? 0) -
      paperIndexes.filter((item) => item.status === "completed").length,
  )
  const isBuilding = ["queued", "running", "retry_wait"].includes(
    buildJobQuery.data?.status ?? "",
  )
  const savedHeaderSpec = buildJobQuery.data?.header_spec
  const canReuseHeaderSpec = Boolean(savedHeaderSpec?.fields.length)

  if (indexQuery.isPending || missingCount === 0) {
    return null
  }

  const handleBuild = async () => {
    if (!canReuseHeaderSpec) {
      navigate("/workspaces")
      return
    }
    try {
      await buildIndex.mutateAsync({
        header_mode: buildJobQuery.data?.header_mode ?? "default",
        ...(buildJobQuery.data?.header_mode === "custom"
          ? { header_fields: savedHeaderSpec?.fields }
          : {}),
      })
      toast.success("\u5df2\u52a0\u5165 Workspace \u7d22\u5f15\u6784\u5efa\u961f\u5217\u3002")
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : "\u63d0\u4ea4 Workspace \u7d22\u5f15\u6784\u5efa\u4efb\u52a1\u5931\u8d25",
      )
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-wrap items-center justify-between gap-3 border-b bg-amber-50/70 px-3 py-2 text-sm dark:bg-amber-950/20">
      <p className="text-muted-foreground">
        {"\u5f53\u524d Workspace \u6709 "}
        <strong className="font-medium text-foreground">{missingCount}</strong>
        {" \u7bc7\u8bba\u6587\u7f3a\u5c11\u53ef\u7528\u7684 L2 \u7d22\u5f15\uff1b\u4ecd\u53ef\u7ee7\u7eed\u5bf9\u8bdd\u3002"}
      </p>
      <Button
        size="sm"
        variant="outline"
        className="min-h-9"
        disabled={buildIndex.isPending || isBuilding}
        onClick={() => void handleBuild()}
      >
        {buildIndex.isPending || isBuilding ? <RefreshCw className="size-3.5 animate-spin" /> : null}
        {isBuilding
          ? "\u6b63\u5728\u6784\u5efa\u7d22\u5f15"
          : canReuseHeaderSpec
            ? "\u6784\u5efa\u672a\u5b8c\u6210\u7d22\u5f15"
            : "\u9009\u62e9\u6784\u5efa\u65b9\u5f0f"}
      </Button>
    </div>
  )
}

function ChatSurface({ emptyTitle, emptyDescription, placeholder, hero, workspaceSelectionEnabled = false, viewportClassName, workspaceId, onWorkspaceChange }: Omit<ChatThreadProps, "thread"> & { workspaceId?: string | null; onWorkspaceChange: (workspaceId?: string) => void }) {
  const messageCount = useAuiState((state) => state.thread.messages.length)

  if (hero && messageCount === 0) {
    return (
      <ThreadPrimitive.Root className="flex min-h-0 flex-1 flex-col">
        {workspaceId ? <WorkspaceL2Notice workspaceId={workspaceId} /> : null}
        <div className="m-auto grid w-full gap-7 px-4 py-12">
          <div className="mx-auto grid max-w-2xl gap-3 text-center">
            <h1 className="text-3xl font-semibold tracking-tight md:text-4xl">{emptyTitle}</h1>
            <p className="text-sm leading-6 text-muted-foreground md:text-base">{emptyDescription}</p>
          </div>
          <Composer placeholder={placeholder} hero workspaceSelectionEnabled={workspaceSelectionEnabled} workspaceId={workspaceId} onWorkspaceChange={onWorkspaceChange} />
          <p className="text-center text-xs text-muted-foreground" aria-live="polite">当前对话会按需使用可用工具，并始终在当前消息树中完成回答。</p>
        </div>
      </ThreadPrimitive.Root>
    )
  }

  return (
    <ThreadPrimitive.Root className="flex min-h-0 flex-1 flex-col">
      {workspaceId ? <WorkspaceL2Notice workspaceId={workspaceId} /> : null}
      <ThreadPrimitive.Viewport className={cn("flex min-h-0 flex-1 flex-col overflow-y-auto py-3", viewportClassName)}>
        <ThreadPrimitive.Empty>
          <div className="m-auto grid max-w-sm gap-2 px-6 text-center">
            <strong className="text-base">{emptyTitle}</strong>
            <span className="text-sm leading-6 text-muted-foreground">{emptyDescription}</span>
          </div>
        </ThreadPrimitive.Empty>
        <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage, UserEditComposer: EditComposer }} />
      </ThreadPrimitive.Viewport>
      <div className="border-t bg-card/80 p-3 backdrop-blur">
        <Composer placeholder={placeholder} workspaceSelectionEnabled={workspaceSelectionEnabled} workspaceId={workspaceId} onWorkspaceChange={onWorkspaceChange} />
      </div>
    </ThreadPrimitive.Root>
  )
}

export function ChatThread({ thread, emptyTitle, emptyDescription, placeholder, hero = false, workspaceSelectionEnabled = false, viewportClassName }: ChatThreadProps) {
  const persistedIdsRef = useRef(new Set<string>())
  const [workspaceId, setWorkspaceId] = useState(thread.workspace_id)
  const queryClient = useQueryClient()
  const history = useMemo<ThreadHistoryAdapter>(() => ({
    async load() {
      const repository = await fetchChatMessages(thread.id)
      persistedIdsRef.current = new Set(repository.messages.map((row) => row.id))
      return {
        headId: repository.headId ?? null,
        messages: repository.messages.map((row) => ({
          parentId: row.parent_id ?? null,
          message: {
            id: row.id,
            role: row.role,
            content: row.content_parts,
            createdAt: new Date(row.created_at),
            metadata: { custom: {} },
            ...(row.role === "assistant"
              ? { status: row.status === "complete" ? { type: "complete" as const } : { type: "incomplete" as const, reason: "error" as const } }
              : {}),
          } as unknown as ThreadMessage,
        })),
      }
    },
    async append() {
      // POST /api/chat/runs atomically persists the user and assistant messages.
    },
  }), [thread.id])

  const adapter = useMemo<ChatModelAdapter>(() => ({
    async *run(options) {
      yield* streamChat(thread.id, persistedIdsRef.current, options)
      void queryClient.invalidateQueries({ queryKey: queryKeys.chatThreads })
    },
  }), [queryClient, thread.id])
  const runtime = useLocalRuntime(adapter, { adapters: { history } })

  return (
    <ChatScopeContext.Provider value={{ threadId: thread.id, workspaceId }}>
      <AssistantRuntimeProvider runtime={runtime}>
        <ChatSurface
          emptyTitle={emptyTitle}
          emptyDescription={emptyDescription}
          placeholder={placeholder}
          hero={hero}
          workspaceSelectionEnabled={workspaceSelectionEnabled}
          viewportClassName={viewportClassName}
          workspaceId={workspaceId}
          onWorkspaceChange={setWorkspaceId}
        />
      </AssistantRuntimeProvider>
    </ChatScopeContext.Provider>
  )
}
