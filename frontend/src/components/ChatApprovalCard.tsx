import { ApprovalPreviewItem } from "../api/chat";
import { ZH_TW } from "../i18n/zh-TW";

interface ChatApprovalCardProps {
  approval: ApprovalPreviewItem;
  submitting: boolean;
  onApprove: (approvalId: number) => void;
  onReject: (approvalId: number) => void;
}

export function ChatApprovalCard({
  approval,
  submitting,
  onApprove,
  onReject,
}: ChatApprovalCardProps) {
  const copy = ZH_TW.chatPage;
  const isPending = approval.status === "pending";
  const summaryText = copy.formatApprovalSummary(
    approval.action,
    approval.status,
    approval.next_class_id,
    approval.nearest_class_id,
    approval.result_class_id,
    approval.target_class_id
  );
  const cropBox = approval.preview_bbox
    ? `${approval.preview_bbox[0]} ${approval.preview_bbox[1]} ${Math.max(1, approval.preview_bbox[2])} ${Math.max(1, approval.preview_bbox[3])}`
    : "0 0 100 100";

  return (
    <section
      aria-live="polite"
      className={isPending ? "glass approval-card-pending" : "glass"}
    >
      <div className="approval-head">
        <h2 className="approval-title">
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className={isPending ? "tone-warn" : "text-muted"}
          >
            <path d="M12 9v4M12 17h.01" />
            <path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" />
          </svg>
          <span>{isPending ? copy.needsApprovalTitle : copy.resolvedApprovalTitle}</span>
        </h2>
        <span className="approval-code">
          {copy.formatCandidateCode(approval.candidate_id)}
        </span>
      </div>

      <div className="approval-body">
        {approval.preview_image_url && approval.image_width && approval.image_height ? (
          <svg viewBox={cropBox} className="approval-crop-svg" aria-hidden="true">
            <image
              href={approval.preview_image_url}
              width={approval.image_width}
              height={approval.image_height}
            />
          </svg>
        ) : null}
        <p className="approval-desc">{summaryText}</p>
      </div>

      {isPending ? (
        <div className="approval-actions">
          <button
            type="button"
            className="btn-primary"
            disabled={submitting}
            onClick={() => onApprove(approval.approval_id)}
          >
            {submitting ? copy.submittingDecision : copy.approveCreateBtn}
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={submitting}
            onClick={() => onReject(approval.approval_id)}
          >
            {copy.rejectBtn}
          </button>
        </div>
      ) : null}
    </section>
  );
}
