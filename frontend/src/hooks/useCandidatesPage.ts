import { useCallback, useEffect, useRef, useState } from "react";
import {
  approveCandidate,
  CandidateCounts,
  CandidateDetailResponse,
  CandidateFilterTab,
  CandidateListItem,
  getCandidateDetail,
  listCandidates,
  mergeCandidate,
  rejectCandidate,
} from "../api/candidates";
import { ApiClientError } from "../api/client";
import { ZH_TW } from "../i18n/zh-TW";

const DEFAULT_COUNTS: CandidateCounts = {
  pending: 0,
  approved: 0,
  merged: 0,
  rejected: 0,
  closed: 0,
  all: 0,
};

export function useCandidatesPage(onRefreshHealth: () => void) {
  const copy = ZH_TW.candidatesPage;
  const [tab, setTab] = useState<CandidateFilterTab>("pending");
  const [page, setPage] = useState<number>(1);
  const [items, setItems] = useState<CandidateListItem[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [totalPages, setTotalPages] = useState<number>(1);
  const [counts, setCounts] = useState<CandidateCounts>(DEFAULT_COUNTS);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<CandidateDetailResponse | null>(null);
  const [listLoading, setListLoading] = useState<boolean>(true);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [listError, setListError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const detailReqSeq = useRef<number>(0);

  const loadDetail = useCallback(async (candidateId: number) => {
    const seq = ++detailReqSeq.current;
    setDetailLoading(true);
    setDetailError(null);
    try {
      const res = await getCandidateDetail(candidateId);
      if (seq === detailReqSeq.current) {
        setDetail(res);
      }
    } catch (err) {
      if (seq === detailReqSeq.current) {
        setDetailError(
          err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
        );
      }
    } finally {
      if (seq === detailReqSeq.current) {
        setDetailLoading(false);
      }
    }
  }, []);

  const loadList = useCallback(
    async (
      nextTab: CandidateFilterTab,
      nextPage: number,
      preserveId: number | null = null
    ) => {
      setListLoading(true);
      setListError(null);
      try {
        const res = await listCandidates(nextTab, nextPage, 20);
        setItems(res.items);
        setTotal(res.total);
        setTotalPages(res.total_pages);
        setCounts(res.counts);
        if (preserveId !== null) {
          setSelectedId(preserveId);
        } else if (res.items.length > 0) {
          setSelectedId((prev) =>
            prev !== null && res.items.some((r) => r.candidate_id === prev)
              ? prev
              : res.items[0].candidate_id
          );
        } else {
          setSelectedId(null);
          setDetail(null);
        }
      } catch (err) {
        setListError(
          err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
        );
      } finally {
        setListLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    void loadList(tab, page);
  }, [tab, page, loadList]);

  useEffect(() => {
    if (selectedId !== null) {
      void loadDetail(selectedId);
    }
  }, [selectedId, loadDetail]);

  const handleSelectTab = (nextTab: CandidateFilterTab) => {
    setActionError(null);
    setDetail(null);
    setSelectedId(null);
    setPage(1);
    setTab(nextTab);
  };

  const handleSelectCandidate = (candidateId: number) => {
    setActionError(null);
    setSelectedId(candidateId);
  };

  const runDecision = async (candidateId: number, op: () => Promise<unknown>) => {
    setSubmitting(true);
    setActionError(null);
    try {
      await op();
      onRefreshHealth();
      await Promise.all([
        loadDetail(candidateId),
        loadList(tab, page, candidateId),
      ]);
    } catch (err) {
      setActionError(
        err instanceof ApiClientError ? err.message : copy.actionFailed
      );
    } finally {
      setSubmitting(false);
    }
  };

  return {
    tab,
    page,
    setPage,
    items,
    total,
    totalPages,
    counts,
    selectedId,
    detail,
    listLoading,
    detailLoading,
    listError,
    detailError,
    submitting,
    actionError,
    reloadList: () => void loadList(tab, page),
    reloadDetail: () => {
      if (selectedId !== null) {
        void loadDetail(selectedId);
      }
    },
    handleSelectTab,
    handleSelectCandidate,
    onApprove: (cid: number) => void runDecision(cid, () => approveCandidate(cid)),
    onMerge: (cid: number, targetCid: number) =>
      void runDecision(cid, () => mergeCandidate(cid, targetCid)),
    onReject: (cid: number) => void runDecision(cid, () => rejectCandidate(cid)),
  };
}
