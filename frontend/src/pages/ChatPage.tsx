import { ChangeEvent, FormEvent, useRef, useState } from "react";
import { HealthStatus } from "../api/client";
import { ChatApprovalCard } from "../components/ChatApprovalCard";
import { ChatMessageList } from "../components/ChatMessageList";
import { ChatPhotoCard } from "../components/ChatPhotoCard";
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
    }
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
          <button
            type="button"
            className="btn-primary"
            onClick={() => void chat.initConversation()}
          >
            {ZH_TW.status.retryLoad}
          </button>
        </section>
      ) : null}

      {chat.loading ? (
        <section className="glass" aria-busy="true">
          <p className="text-secondary">{ZH_TW.status.loadingData}</p>
        </section>
      ) : (
        <div className="chat-two-col">
          <section className="glass chat-panel" aria-label={copy.dialogAria}>
            <div className="chat-stream">
              <ChatMessageList
                messages={chat.messages}
                stepsByMessage={chat.stepsByMessage}
                inspectionsById={chat.inspectionsById}
                showSteps={showSteps}
                isRunning={chat.runningTurn}
                activeUserMsgId={chat.activeUserMsgId}
              />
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
                  rows={2}
                  value={inputText}
                  placeholder={copy.inputPlaceholder}
                  className="chat-textarea"
                  onChange={(e) => setInputText(e.target.value)}
                />
                <button
                  type="submit"
                  className="chat-send-btn"
                  disabled={!inputText.trim() || chat.sending || chat.runningTurn}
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
                onSelectDetection={(did) => {
                  chat.setSelectedDetId(did);
                  chat.setMatchedDetIds(null);
                  chat.setExtraMatchedBoxes([]);
                  chat.setMatchedCount(null);
                }}
                onFindSame={() => void chat.findSame()}
                onClearSelection={() => {
                  chat.setSelectedDetId(null);
                  chat.setMatchedDetIds(null);
                  chat.setExtraMatchedBoxes([]);
                  chat.setMatchedCount(null);
                }}
                onNavigatePage={onNavigatePage}
              />
            ) : null}

            {chat.activeApproval ? (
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
