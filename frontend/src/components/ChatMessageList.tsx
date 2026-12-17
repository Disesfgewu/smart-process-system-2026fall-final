import {
  ChatMessageItem,
  InspectionDetailResponse,
  ToolStepItem,
} from "../api/chat";
import { ChatRichText } from "./ChatRichText";
import { ZH_TW } from "../i18n/zh-TW";

interface ChatMessageListProps {
  messages: ChatMessageItem[];
  stepsByMessage: Record<string, ToolStepItem[]>;
  inspectionsById: Record<string, InspectionDetailResponse>;
  showSteps: boolean;
  isRunning: boolean;
  activeUserMsgId: number | null;
}

function StepTraceList({ steps }: { steps: ToolStepItem[] }) {
  const copy = ZH_TW.chatPage;
  if (steps.length === 0) {
    return null;
  }
  return (
    <ol className="trace-list" aria-label={copy.stepsListAria}>
      {steps.map((step, i) => {
        const dotClass =
          step.status === "ok"
            ? "trace-dot-ok"
            : step.status === "error"
            ? "trace-dot-err"
            : step.status === "held" || step.status === "denied"
            ? "trace-dot-hold"
            : "trace-dot-run";
        const rowClass =
          step.status === "error"
            ? "trace-row trace-row-err"
            : step.status === "held" || step.status === "denied"
            ? "trace-row trace-row-hold"
            : "trace-row";
        const note =
          step.status === "error"
            ? [step.error_reason, step.fix_hint].filter(Boolean).join(" ")
            : step.status === "held"
            ? copy.stepStatusHeld
            : step.status === "denied"
            ? step.error_reason || copy.stepStatusDenied
            : step.status === "running"
            ? copy.stepStatusRunning
            : step.summary || copy.stepStatusOk;
        return (
          <li key={`${step.call_id ?? "live"}-${i}`} className={rowClass}>
            <span className={`trace-dot ${dotClass}`} aria-hidden="true" />
            <span className="trace-main">
              <span className="trace-label">
                {`${step.display_name}${copy.stepAttemptSuffix(step.attempt_no)}`}
              </span>
              <span className="trace-note">{note}</span>
            </span>
            <span className="trace-ms">
              {copy.formatDurationMs(step.duration_ms)}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

export function ChatMessageList({
  messages,
  stepsByMessage,
  inspectionsById,
  showSteps,
  isRunning,
  activeUserMsgId,
}: ChatMessageListProps) {
  const copy = ZH_TW.chatPage;

  if (messages.length === 0) {
    return <p className="chat-empty-hint">{copy.emptyHistory}</p>;
  }

  let currentTurnUserMsgId: number | null = null;
  const activeSteps =
    activeUserMsgId !== null ? stepsByMessage[String(activeUserMsgId)] ?? [] : [];
  const lastMsg = messages[messages.length - 1];
  const hasOpenUserTurn = lastMsg.role === "user" && isRunning;

  return (
    <>
      {messages.map((msg) => {
        if (msg.role === "user") {
          currentTurnUserMsgId = msg.message_id;
          return (
            <div key={msg.message_id} className="msg-user-wrap">
              {msg.image_url ? (
                <div className="msg-photo-chip">
                  <img
                    src={msg.image_url}
                    alt={copy.messagePhotoChip}
                    className="msg-photo-thumb"
                  />
                  <span>{copy.messagePhotoChip}</span>
                </div>
              ) : null}
              <div className="msg-user-bubble">{msg.content}</div>
            </div>
          );
        }

        const insp =
          msg.inspection_id !== null
            ? inspectionsById[String(msg.inspection_id)]
            : undefined;
        const turnSteps =
          currentTurnUserMsgId !== null
            ? stepsByMessage[String(currentTurnUserMsgId)] ?? []
            : [];

        return (
          <div key={msg.message_id} className="page-stack">
            <div className="msg-asst-wrap">
              <div className="msg-asst-avatar" aria-hidden="true">
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <circle cx="12" cy="12" r="3" />
                  <path d="M3 8V5a2 2 0 0 1 2-2h3M16 3h3a2 2 0 0 1 2 2v3M21 16v3a2 2 0 0 1-2 2h-3M8 21H5a2 2 0 0 1-2-2v-3" />
                </svg>
              </div>
              <div className="msg-asst-body">
                <ChatRichText text={msg.content} />
                {insp && insp.comparison_lines.length > 0 ? (
                  <div className="cmp-lines">
                    {insp.comparison_lines.map((line, li) => {
                      const row = copy.formatComparisonRow(line);
                      const boxCls =
                        row.tone === "ok"
                          ? "cmp-line cmp-line-ok"
                          : row.tone === "bad"
                          ? "cmp-line cmp-line-bad"
                          : "cmp-line cmp-line-new";
                      const pillCls =
                        row.tone === "ok"
                          ? "cmp-pill cmp-pill-ok"
                          : row.tone === "bad"
                          ? "cmp-pill cmp-pill-bad"
                          : "cmp-pill cmp-pill-new";
                      return (
                        <div key={li} className={boxCls}>
                          <span className="cmp-line-name">{row.name}</span>
                          <span className="cmp-line-count">{row.countText}</span>
                          <span className={pillCls}>{row.verdict}</span>
                        </div>
                      );
                    })}
                  </div>
                ) : null}
              </div>
            </div>
            {showSteps ? <StepTraceList steps={turnSteps} /> : null}
          </div>
        );
      })}

      {hasOpenUserTurn ? (
        <div className="page-stack" aria-live="polite">
          {activeSteps.length === 0 ? (
            <div className="chat-pending-note">
              <span className="trace-dot trace-dot-run" aria-hidden="true" />
              <span>{copy.processingLabel}</span>
            </div>
          ) : null}
          {showSteps ? <StepTraceList steps={activeSteps} /> : null}
        </div>
      ) : null}
    </>
  );
}
