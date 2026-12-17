import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApprovalPreviewItem,
  ChatMessageItem,
  InspectionDetailResponse,
  ToolStepItem,
  approveAction,
  createConversation,
  deleteConversation,
  getConversation,
  mergeStepsWithSummaries,
  rejectAction,
  sendConversationMessage,
  subscribeConversationEvents,
  uploadImage,
} from "../api/chat";
import { ApiClientError } from "../api/client";
import { ZH_TW } from "../i18n/zh-TW";
import { applyStepFinished, applyStepHeld, applyStepStarted } from "./chatStepEvents";
import { useFindSame } from "./useFindSame";

const STORAGE_KEY = "part_inspector_conversation_id";
// While a turn is running, re-check the server this often in case an SSE event was missed.
const TURN_WATCHDOG_MS = 8000;

export function useChatSession(onRetryHealth: () => void) {
  const activeUserMsgRef = useRef<number | null>(null);
  const [conversationId, setConversationId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [stepsByMessage, setStepsByMessage] = useState<Record<string, ToolStepItem[]>>({});
  const [latestInspection, setLatestInspection] = useState<InspectionDetailResponse | null>(null);
  const [inspectionsById, setInspectionsById] = useState<Record<string, InspectionDetailResponse>>({});
  const [activeApproval, setActiveApproval] = useState<ApprovalPreviewItem | null>(null);

  const [attachedImageId, setAttachedImageId] = useState<number | null>(null);
  const [attachedName, setAttachedName] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [sending, setSending] = useState(false);
  const [runningTurn, setRunningTurn] = useState(false);
  const [activeUserMsgId, setActiveUserMsgId] = useState<number | null>(null);
  const [submittingApproval, setSubmittingApproval] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [connectionLost, setConnectionLost] = useState(false);

  const selection = useFindSame(latestInspection, setErrorMsg);
  const { clearSelection } = selection;

  const applyConversationDetail = useCallback(async (cid: number) => {
    const data = await getConversation(cid);
    setConversationId(data.conversation_id);
    setMessages(data.messages);
    setStepsByMessage((prev) => mergeStepsWithSummaries(prev, data.steps_by_message));
    setLatestInspection(data.latest_inspection);
    setInspectionsById(data.inspections_by_id);
    const pending = [...data.approvals].reverse().find((a) => a.status === "pending");
    setActiveApproval(pending ?? data.approvals[data.approvals.length - 1] ?? null);
    return data;
  }, []);

  // Approval events only carry ids, so reload the full approval preview from the server.
  const refreshApprovals = useCallback(async (cid: number) => {
    try {
      const data = await getConversation(cid);
      const pending = [...data.approvals].reverse().find((a) => a.status === "pending");
      setActiveApproval(pending ?? data.approvals[data.approvals.length - 1] ?? null);
    } catch {
      // The next event or the watchdog will retry
    }
  }, []);

  const endTurn = useCallback(() => {
    setRunningTurn(false);
    activeUserMsgRef.current = null;
    setActiveUserMsgId(null);
  }, []);

  // Finish the turn if the reply already exists or the server is no longer running it.
  const checkTurn = useCallback(
    async (cid: number) => {
      const userMsgId = activeUserMsgRef.current;
      if (userMsgId === null) {
        return;
      }
      try {
        const data = await getConversation(cid);
        const replied = data.messages.some((m) => m.role === "assistant" && m.message_id > userMsgId);
        if (replied || data.turn_running === false) {
          endTurn();
          await applyConversationDetail(cid);
          if (!replied) {
            setErrorMsg(ZH_TW.chatPage.turnLostMessage);
          }
        }
      } catch {
        // Backend unreachable; keep waiting and let the connection banner explain
      }
    },
    [applyConversationDetail, endTurn]
  );

  const initConversation = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    setLoadFailed(false);
    try {
      const saved = sessionStorage.getItem(STORAGE_KEY);
      if (saved) {
        try {
          await applyConversationDetail(Number(saved));
          return;
        } catch {
          sessionStorage.removeItem(STORAGE_KEY);
        }
      }
      const created = await createConversation();
      sessionStorage.setItem(STORAGE_KEY, String(created.conversation_id));
      await applyConversationDetail(created.conversation_id);
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
      setLoadFailed(true);
    } finally {
      setLoading(false);
    }
  }, [applyConversationDetail]);

  useEffect(() => {
    void initConversation();
  }, [initConversation]);

  useEffect(() => {
    if (conversationId === null) {
      return undefined;
    }
    let lost = false;
    const onConnection = (state: "open" | "lost") => {
      if (state === "lost") {
        lost = true;
        setConnectionLost(true);
      } else if (lost) {
        // Events sent while disconnected are gone; resync from the database.
        lost = false;
        setConnectionLost(false);
        void checkTurn(conversationId);
        void refreshApprovals(conversationId);
      }
    };
    return subscribeConversationEvents(
      conversationId,
      (evType, data) => {
        const curId = activeUserMsgRef.current;
        const key = curId !== null ? String(curId) : "live";
        if (evType === "step_started") {
          setStepsByMessage((prev) => applyStepStarted(prev, key, data));
        } else if (evType === "step_finished") {
          setStepsByMessage((prev) => applyStepFinished(prev, key, data));
        } else if (evType === "approval_required") {
          setStepsByMessage((prev) => applyStepHeld(prev, key));
          void refreshApprovals(conversationId);
        } else if (evType === "approval_resolved") {
          void refreshApprovals(conversationId);
        } else if (evType === "message") {
          endTurn();
          clearSelection();
          void applyConversationDetail(conversationId);
          onRetryHealth();
        } else if (evType === "run_failed") {
          endTurn();
          setErrorMsg(String(data.message ?? ZH_TW.errors.networkMessage));
          void applyConversationDetail(conversationId);
        }
      },
      onConnection
    );
  }, [conversationId, applyConversationDetail, refreshApprovals, checkTurn, endTurn, clearSelection, onRetryHealth]);

  useEffect(() => {
    if (!runningTurn || conversationId === null) {
      return undefined;
    }
    const timer = window.setInterval(() => void checkTurn(conversationId), TURN_WATCHDOG_MS);
    return () => window.clearInterval(timer);
  }, [runningTurn, conversationId, checkTurn]);

  const attachFile = async (file: File) => {
    setUploading(true);
    setErrorMsg(null);
    try {
      const res = await uploadImage(file);
      setAttachedImageId(res.image_id);
      setAttachedName(file.name);
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally {
      setUploading(false);
    }
  };

  const clearAttached = () => {
    setAttachedImageId(null);
    setAttachedName("");
  };

  const sendMessage = async (text: string): Promise<boolean> => {
    if (conversationId === null || !text.trim() || sending || runningTurn) {
      return false;
    }
    setSending(true);
    setErrorMsg(null);
    try {
      const userMsg = await sendConversationMessage(conversationId, text.trim(), attachedImageId);
      clearAttached();
      setMessages((prev) => [...prev, userMsg]);
      activeUserMsgRef.current = userMsg.message_id;
      setActiveUserMsgId(userMsg.message_id);
      setRunningTurn(true);
      return true;
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
      return false;
    } finally {
      setSending(false);
    }
  };

  const removeConversation = async () => {
    if (conversationId === null) {
      return;
    }
    try {
      await deleteConversation(conversationId);
      sessionStorage.removeItem(STORAGE_KEY);
      setMessages([]);
      setStepsByMessage({});
      setLatestInspection(null);
      setInspectionsById({});
      setActiveApproval(null);
      clearSelection();
      await initConversation();
      onRetryHealth();
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    }
  };

  const decideApproval = async (approvalId: number, approve: boolean) => {
    setSubmittingApproval(true);
    setErrorMsg(null);
    try {
      await (approve ? approveAction(approvalId) : rejectAction(approvalId));
      if (conversationId !== null) {
        await applyConversationDetail(conversationId);
      }
      onRetryHealth();
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally {
      setSubmittingApproval(false);
    }
  };

  const dismissError = () => setErrorMsg(null);

  return {
    ...selection,
    conversationId,
    messages,
    stepsByMessage,
    latestInspection,
    inspectionsById,
    activeApproval,
    attachedImageId,
    attachedName,
    loading,
    uploading,
    sending,
    runningTurn,
    activeUserMsgId,
    submittingApproval,
    errorMsg,
    loadFailed,
    connectionLost,
    dismissError,
    initConversation,
    attachFile,
    clearAttached,
    sendMessage,
    removeConversation,
    decideApproval,
  };
}
