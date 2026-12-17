import { ChangeEvent, FormEvent, KeyboardEvent, useEffect, useRef, useState } from "react";
import { HealthStatus } from "../api/client";
import { ChatApprovalCard } from "../components/ChatApprovalCard";
import { ChatMessageList } from "../components/ChatMessageList";
import { ChatPhotoCard } from "../components/ChatPhotoCard";
import { ConversationOrderPanel } from "../components/ConversationOrderPanel";
import { useChatSession } from "../hooks/useChatSession";
import { PageKey, ZH_TW } from "../i18n/zh-TW";

interface ChatPageProps {
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
  onNavigatePage: (page: PageKey) => void;
}

export function ChatPage({ health, onRetryHealth, onNavigatePage }: ChatPageProps) {
  const copy = ZH_TW.chatPage;
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [inputText, setInputText] = useState("");
  const [showSteps, setShowSteps] = useState(true);
  const [confirmDel, setConfirmDel] = useState(false);
  const chat = useChatSession(onRetryHealth);
  const streamRef = useRef<HTMLDivElement | null>(null);
  const stickToBottomRef = useRef(true);
  const pendingApproval = chat.activeApproval?.status === "pending" ? chat.activeApproval : null;
  const canSend = inputText.trim().length > 0 && !chat.sending && !chat.runningTurn;
  const selectDetection = (did: number | null) => {
    chat.setSelectedDetId(did);
    chat.setMatchedDetIds(null);
    chat.setExtraMatchedBoxes([]);
    chat.setMatchedCount(null);
  };

  // Follow new messages, steps and approval cards unless the user scrolled up to read history.
  useEffect(() => {
    const el = streamRef.current;
    if (el && stickToBottomRef.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [chat.messages, chat.stepsByMessage, chat.runningTurn, pendingApproval, chat.loading]);

  const handleStreamScroll = () => {
    const el = streamRef.current;
    if (el) {
      stickToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    }
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) {
      void chat.attachFile(file);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const ok = await chat.sendMessage(inputText);
    if (ok) {
      setInputText("");
      stickToBottomRef.current = true;
    }
  };

  // Enter sends and Shift+Enter breaks the line. An Enter that only confirms an IME candidate is ignored.
  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing || e.keyCode === 229) return;
    e.preventDefault();
    if (canSend) e.currentTarget.form?.requestSubmit();
  };

  const handleConfirmDelete = async () => {
    setConfirmDel(false);
    await chat.removeConversation();
  };

  const pendingTotal = health?.pending_candidates ?? 0;

  return (
    <div className="page-stack">
      <header className="page-header">
        <h1 className="page-title">{copy.title}</h1>
        <div className="chat-header-pills">
          {chat.latestInspection ? (
            <span
              className={`pill ${
                chat.latestInspection.result === "match"
                  ? "pill-success"
                  : chat.latestInspection.result === "mismatch"
                  ? "pill-error"
                  : "pill-warn"
              }`}
            >
              {copy.formatInspectionPill(chat.latestInspection.result)}
            </span>
          ) : null}
          {pendingTotal > 0 ? (
            <span className="pill pill-warn">{copy.formatPendingPill(pendingTotal)}</span>
          ) : null}
          <button
            type="button"
            aria-pressed={showSteps}
            className={showSteps ? "chat-pill-active" : "chat-pill-outline"}
            onClick={() => setShowSteps((v) => !v)}
          >
            {showSteps ? copy.hideSteps : copy.showSteps}
          </button>
          <button
            type="button"
            className="chat-del-btn"
            onClick={() => setConfirmDel(true)}
          >
            {copy.deleteChatBtn}
          </button>
        </div>
      </header>

      {confirmDel ? (
        <div role="alertdialog" aria-label={copy.deleteDialogAria} className="chat-del-dialog">
          <p className="chat-del-text">{copy.deleteDialogText}</p>
          <button
            type="button"
            className="btn-danger"
            onClick={() => void handleConfirmDelete()}
          >
            {copy.deleteConfirmBtn}
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => setConfirmDel(false)}
          >
            {copy.cancelBtn}
          </button>
        </div>
      ) : null}

      {chat.errorMsg ? (
        <section className="error-banner" role="alert">
          <p className="text-secondary">{chat.errorMsg}</p>
          {chat.loadFailed ? (
            <button
              type="button"
              className="btn-primary"
              onClick={() => void chat.initConversation()}
            >
              {ZH_TW.status.retryLoad}
            </button>
          ) : (
            <button type="button" className="btn-secondary" onClick={chat.dismissError}>
              {copy.dismissErrorBtn}
            </button>
          )}
        </section>
      ) : null}

      {chat.connectionLost ? (
        <section className="chat-conn-banner" role="status">
          {copy.connectionLostBanner}
        </section>
      ) : null}

      {chat.loading ? (
        <section className="glass" aria-busy="true">
          <p className="text-secondary">{ZH_TW.status.loadingData}</p>
        </section>
      ) : (
        <div className="chat-two-col">
          <section className="glass chat-panel" aria-label={copy.dialogAria}>
            <div className="chat-stream" ref={streamRef} onScroll={handleStreamScroll}>
              <ChatMessageList
                messages={chat.messages}
                stepsByMessage={chat.stepsByMessage}
                inspectionsById={chat.inspectionsById}
                showSteps={showSteps}
                isRunning={chat.runningTurn}
                activeUserMsgId={chat.activeUserMsgId}
              />
              {pendingApproval ? (
                <ChatApprovalCard
                  approval={pendingApproval}
                  submitting={chat.submittingApproval}
                  onApprove={(aid) => void chat.decideApproval(aid, true)}
                  onReject={(aid) => void chat.decideApproval(aid, false)}
                />
              ) : null}
            </div>

            <form
              aria-label={copy.inputFormAria}
              className="chat-form"
              onSubmit={(e) => void handleSubmit(e)}
            >
              {chat.attachedImageId !== null ? (
                <div className="chat-attached-row">
                  <span>{copy.formatAttachedPhoto(chat.attachedName)}</span>
                  <button
                    type="button"
                    className="photo-link-btn"
                    onClick={() => chat.clearAttached()}
                  >
                    {copy.clearAttachedPhoto}
                  </button>
                </div>
              ) : null}
              <div className="chat-form-row">
                <input
                  ref={fileRef}
                  type="file"
                  accept="image/*"
                  className="hidden-file-input"
                  onChange={handleFileChange}
                />
                <button
                  type="button"
                  aria-label={copy.attachPhotoAria}
                  disabled={chat.uploading || chat.runningTurn}
                  className={
                    chat.attachedImageId !== null
                      ? "chat-photo-btn chat-photo-btn-ready"
                      : "chat-photo-btn"
                  }
                  onClick={() => fileRef.current?.click()}
                >
                  <svg
                    width="20"
                    height="20"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z" />
                    <circle cx="12" cy="13" r="4" />
                  </svg>
                </button>
                <label htmlFor="chat-q-input" className="sr-only-label">
                  {copy.inputLabel}
                </label>
                <textarea
                  id="chat-q-input"
                  rows={1}
                  value={inputText}
                  placeholder={copy.inputPlaceholder}
                  className="chat-textarea"
                  onChange={(e) => setInputText(e.target.value)}
                  onKeyDown={handleKeyDown}
                />
                <button
                  type="submit"
                  className="chat-send-btn"
                  disabled={!canSend}
                >
                  {chat.sending || chat.runningTurn ? copy.sendingBtn : copy.sendBtn}
                </button>
              </div>
            </form>
          </section>

          <aside className="chat-aside" aria-label={copy.asideAria}>
            {chat.latestInspection ? (
              <ChatPhotoCard
                inspection={chat.latestInspection}
                selectedDetectionId={chat.selectedDetId}
                matchedDetectionIds={chat.matchedDetIds}
                extraMatchedBoxes={chat.extraMatchedBoxes}
                matchedCount={chat.matchedCount}
                findingSame={chat.findingSame}
                onSelectDetection={(did) => selectDetection(did)}
                onFindSame={() => void chat.findSame()}
                onClearSelection={() => selectDetection(null)}
                onNavigatePage={onNavigatePage}
              />
            ) : null}
            <ConversationOrderPanel conversationId={chat.conversationId} onNavigatePage={onNavigatePage} />

            {chat.activeApproval && !pendingApproval ? (
              <ChatApprovalCard
                approval={chat.activeApproval}
                submitting={chat.submittingApproval}
                onApprove={(aid) => void chat.decideApproval(aid, true)}
                onReject={(aid) => void chat.decideApproval(aid, false)}
              />
            ) : null}
          </aside>
        </div>
      )}
    </div>
  );
}
