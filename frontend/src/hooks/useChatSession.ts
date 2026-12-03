import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApprovalPreviewItem,
  ChatMessageItem,
  InspectionDetailResponse,
  ToolStepItem,
  approveAction,
  createConversation,
  deleteConversation,
  findSameInInspection,
  getConversation,
  mergeStepsWithSummaries,
  rejectAction,
  sendConversationMessage,
  subscribeConversationEvents,
  uploadImage,
} from "../api/chat";
import { ApiClientError } from "../api/client";
import { ZH_TW } from "../i18n/zh-TW";

const STORAGE_KEY = "part_inspector_conversation_id";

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

  const [selectedDetId, setSelectedDetId] = useState<number | null>(null);
  const [matchedDetIds, setMatchedDetIds] = useState<number[] | null>(null);
  const [extraMatchedBoxes, setExtraMatchedBoxes] = useState<[number, number, number, number][]>([]);
  const [matchedCount, setMatchedCount] = useState<number | null>(null);
  const [findingSame, setFindingSame] = useState(false);

  const clearSelection = useCallback(() => {
    setSelectedDetId(null);
    setMatchedDetIds(null);
    setExtraMatchedBoxes([]);
    setMatchedCount(null);
  }, []);

  const applyConversationDetail = useCallback(async (cid: number) => {
    const data = await getConversation(cid);
    setConversationId(data.conversation_id);
    setMessages(data.messages);
    setStepsByMessage((prev) => mergeStepsWithSummaries(prev, data.steps_by_message));
    setLatestInspection(data.latest_inspection);
    setInspectionsById(data.inspections_by_id);
    const pending = [...data.approvals].reverse().find((a) => a.status === "pending");
    setActiveApproval(pending ?? data.approvals[data.approvals.length - 1] ?? null);
  }, []);

  const initConversation = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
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
    return subscribeConversationEvents(conversationId, (evType, data) => {
      const curId = activeUserMsgRef.current;
      const key = curId !== null ? String(curId) : "live";
      if (evType === "step_started") {
        setStepsByMessage((prev) => ({
          ...prev,
          [key]: [
            ...(prev[key] ?? []),
            {
              display_name: String(data.display_name ?? ""),
              attempt_no: Number(data.attempt_no ?? 1),
              status: "running",
              duration_ms: null,
            },
          ],
        }));
      } else if (evType === "step_finished") {
        setStepsByMessage((prev) => {
          const list = [...(prev[key] ?? [])];
          const revIdx = [...list].reverse().findIndex((s) => s.status === "running" || s.status === "held");
          const item: ToolStepItem = {
            call_id: data.call_id ? Number(data.call_id) : undefined,
            display_name: String(data.display_name ?? ""),
            attempt_no: Number(data.attempt_no ?? 1),
            status: (data.status as ToolStepItem["status"]) ?? "ok",
            summary: data.summary ? String(data.summary) : null,
            error_reason: data.error_reason ? String(data.error_reason) : null,
            fix_hint: data.fix_hint ? String(data.fix_hint) : null,
            duration_ms: data.duration_ms !== undefined ? Number(data.duration_ms) : null,
          };
          if (revIdx >= 0) {
            list[list.length - 1 - revIdx] = item;
          } else {
            list.push(item);
          }
          return { ...prev, [key]: list };
        });
      } else if (evType === "approval_required" || evType === "approval_resolved") {
        setActiveApproval(data as unknown as ApprovalPreviewItem);
        if (evType === "approval_required") {
          setStepsByMessage((prev) => {
            const list = [...(prev[key] ?? [])];
            const revIdx = [...list].reverse().findIndex((s) => s.status === "running");
            if (revIdx >= 0) {
              list[list.length - 1 - revIdx] = { ...list[list.length - 1 - revIdx], status: "held" };
            }
            return { ...prev, [key]: list };
          });
        }
      } else if (evType === "message") {
        setRunningTurn(false);
        activeUserMsgRef.current = null;
        setActiveUserMsgId(null);
        clearSelection();
        void applyConversationDetail(conversationId);
        onRetryHealth();
      } else if (evType === "run_failed") {
        setRunningTurn(false);
        activeUserMsgRef.current = null;
        setActiveUserMsgId(null);
        setErrorMsg(String(data.message ?? ZH_TW.errors.networkMessage));
        void applyConversationDetail(conversationId);
      }
    });
  }, [conversationId, applyConversationDetail, onRetryHealth]);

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

  const findSame = async () => {
    if (!latestInspection || selectedDetId === null) {
      return;
    }
    setFindingSame(true);
    setErrorMsg(null);
    try {
      const res = await findSameInInspection(latestInspection.inspection_id, selectedDetId);
      setMatchedDetIds(res.matched_detection_ids);
      setExtraMatchedBoxes(res.extra_boxes ?? []);
      setMatchedCount(res.count);
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally {
      setFindingSame(false);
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

  return {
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
    selectedDetId,
    matchedDetIds,
    extraMatchedBoxes,
    matchedCount,
    findingSame,
    setSelectedDetId,
    setMatchedDetIds,
    setExtraMatchedBoxes,
    setMatchedCount,
    initConversation,
    attachFile,
    clearAttached,
    sendMessage,
    removeConversation,
    findSame,
    decideApproval,
  };
}
