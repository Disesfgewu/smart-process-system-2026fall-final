import { useCallback, useState } from "react";
import { InspectionDetailResponse, findSameInInspection } from "../api/chat";
import { ApiClientError } from "../api/client";
import { ZH_TW } from "../i18n/zh-TW";

/** Selected example part on the photo and the "find the same parts" result. */
export function useFindSame(
  latestInspection: InspectionDetailResponse | null,
  setErrorMsg: (msg: string | null) => void
) {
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

  return {
    selectedDetId,
    matchedDetIds,
    extraMatchedBoxes,
    matchedCount,
    findingSame,
    setSelectedDetId,
    setMatchedDetIds,
    setExtraMatchedBoxes,
    setMatchedCount,
    clearSelection,
    findSame,
  };
}
