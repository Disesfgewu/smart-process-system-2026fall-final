import { useState } from "react";
import { confirmInspection } from "../api/inspections";
import { ApiClientError } from "../api/client";
import { InspectionDetailResponse } from "../api/chat";
import { PageKey, ZH_TW } from "../i18n/zh-TW";
import { OrderAssignPicker } from "./OrderAssignPicker";

interface ChatPhotoCardProps {
  inspection: InspectionDetailResponse;
  selectedDetectionId: number | null;
  matchedDetectionIds: number[] | null;
  extraMatchedBoxes: [number, number, number, number][];
  matchedCount: number | null;
  findingSame: boolean;
  onSelectDetection: (detectionId: number) => void;
  onFindSame: () => void;
  onClearSelection: () => void;
  onNavigatePage: (page: PageKey) => void;
}

export function ChatPhotoCard({
  inspection,
  selectedDetectionId,
  matchedDetectionIds,
  extraMatchedBoxes,
  matchedCount,
  findingSame,
  onSelectDetection,
  onFindSame,
  onClearSelection,
  onNavigatePage,
}: ChatPhotoCardProps) {
  const copy = ZH_TW.chatPage;
  const [saved, setSaved] = useState<{ id: number; counts: Record<string, number> | null } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [pick, setPick] = useState<{ id: number; listId: number | null; code: string | null }>({ id: 0, listId: null, code: null });
  const [assigned, setAssigned] = useState<{ id: number; code: string } | null>(null);
  const justSaved = saved?.id === inspection.inspection_id ? saved : null;
  const confirmed = Boolean(inspection.confirmed_at) || justSaved !== null;
  const picked = pick.id === inspection.inspection_id ? pick : { listId: null, code: null };
  const assignedCode = assigned?.id === inspection.inspection_id ? assigned.code : null;
  const canAssign = !inspection.expected_list_code && assignedCode === null;
  async function confirm() {
    setConfirming(true);
    setConfirmError(null);
    try {
      const id = inspection.inspection_id;
      const listId = canAssign ? picked.listId : null;
      const result = await confirmInspection(id, listId !== null ? { list_id: listId } : {});
      setSaved({ id, counts: result.confirmed_counts });
      if (listId !== null && picked.code) setAssigned({ id, code: picked.code });
    } catch (err) {
      setConfirmError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally { setConfirming(false); }
  }
  const imgW = Math.max(1, inspection.image_width);
  const imgH = Math.max(1, inspection.image_height);
  const viewBox = `0 0 ${imgW} ${imgH}`;

  return (
    <section className="glass" aria-label={copy.formatFoundPartsTitle(inspection.detections.length)}>
      <div className="photo-card-head">
        <h2 className="card-title">
          {copy.formatFoundPartsTitle(inspection.detections.length)}
        </h2>
        <button
          type="button"
          className="photo-link-btn"
          onClick={() => onNavigatePage("classes")}
        >
          {copy.viewClassesLink}
        </button>
      </div>

      <div className="photo-stage">
        <img
          src={inspection.image_url}
          alt={copy.formatFoundPartsTitle(inspection.detections.length)}
          className="photo-stage-img"
        />
        <svg className="photo-overlay" viewBox={viewBox}>
          {inspection.detections.map((det) => {
            const [bx, by, bw, bh] = det.bbox;
            const isMatched = matchedDetectionIds?.includes(det.detection_id) ?? false;
            const isSel = selectedDetectionId === det.detection_id;
            const isUnseen = det.decision !== "known" || det.class_id === null;
            const rectKind = isMatched
              ? "bbox-rect-match"
              : isUnseen
              ? "bbox-rect-unseen"
              : "bbox-rect-known";
            const tagKind = isMatched
              ? "bbox-tag-bg-match"
              : isUnseen
              ? "bbox-tag-bg-unseen"
              : "bbox-tag-bg-known";
            const label =
              det.decision === "known" && det.class_id !== null
                ? String(det.class_id)
                : "?";
            const tagW = Math.max(24, label.length * 10 + 12);
            const tagY = by >= 22 ? by - 22 : by + 2;

            return (
              <g
                key={det.detection_id}
                role="button"
                tabIndex={0}
                className="bbox-group"
                aria-pressed={isSel}
                aria-label={copy.formatDetectionAria(det.class_id, det.decision, isMatched)}
                onClick={() => onSelectDetection(det.detection_id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelectDetection(det.detection_id);
                  }
                }}
              >
                <rect
                  x={bx}
                  y={by}
                  width={bw}
                  height={bh}
                  rx={4}
                  className={`bbox-rect ${rectKind} ${isSel ? "bbox-rect-sel" : ""}`}
                />
                <rect x={bx} y={tagY} width={tagW} height={20} rx={5} className={tagKind} />
                <text x={bx + 6} y={tagY + 14} className="bbox-tag-text">
                  {label}
                </text>
              </g>
            );
          })}
          {extraMatchedBoxes.map((box, idx) => (
            <rect
              key={`extra-match-${idx}`}
              x={box[0]}
              y={box[1]}
              width={box[2]}
              height={box[3]}
              rx={4}
              className="bbox-rect bbox-rect-match"
            />
          ))}
        </svg>
      </div>

      {(inspection.detections.some((det) => det.find_mode === "example" || det.find_mode === "class") || extraMatchedBoxes.length > 0 || matchedCount !== null) ?
        <p className="search-candidate-tip" role="status">{copy.candidateSearchTip}</p> : null}
      <p className="photo-caption">{copy.photoSectionHint}</p>
      {canAssign ? (
        <OrderAssignPicker inspectionId={inspection.inspection_id} confirmed={confirmed} value={picked.listId}
          onChange={(listId, code) => setPick({ id: inspection.inspection_id, listId, code })}
          onAssigned={(code) => setAssigned({ id: inspection.inspection_id, code })} />
      ) : null}
      <div className="photo-confirm-bar">
        {confirmed ? <span className="pill pill-success">{copy.confirmed}</span> :
          <button type="button" className="btn-primary" disabled={confirming} onClick={() => void confirm()}>
            {confirming ? copy.confirmingInspection : copy.confirmInspection}
          </button>}
        <button type="button" className="photo-link-btn" onClick={() => onNavigatePage("inspections")}>
          {copy.viewInspections}
        </button>
        {confirmError ? <p role="alert">{confirmError}</p> : null}
      </div>
      {justSaved ? (
        <div className="photo-confirm-note" role="status">
          <p>{copy.formatConfirmSaved(justSaved.counts)}</p>
          <p>{copy.confirmSampleHint}</p>
        </div>
      ) : confirmed ? null : <p className="photo-caption">{copy.confirmExplain}</p>}
      {assignedCode ? (
        <div className="photo-confirm-note" role="status">
          <p>{ZH_TW.orderAssign.formatAssigned(assignedCode)}</p>
          <button type="button" className="photo-link-btn" onClick={() => onNavigatePage("orders")}>
            {ZH_TW.orderAssign.viewOrders}
          </button>
        </div>
      ) : null}

      {selectedDetectionId !== null ? (
        <div className="photo-pick-bar" aria-live="polite">
          <span className="photo-pick-text">
            {matchedDetectionIds !== null
              ? copy.formatMatchedText(matchedCount ?? matchedDetectionIds.length)
              : copy.selectedExampleText}
          </span>
          <button
            type="button"
            className="btn-primary"
            disabled={findingSame}
            onClick={onFindSame}
          >
            {findingSame ? copy.findingSameBtn : copy.findSameBtn}
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={findingSame}
            onClick={onClearSelection}
          >
            {copy.cancelBtn}
          </button>
        </div>
      ) : null}
    </section>
  );
}
