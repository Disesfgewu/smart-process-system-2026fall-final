import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiClientError } from "../api/client";
import {
  activateModel,
  getImageRecomputeStatus,
  getModelEvaluation,
  getProviders,
  ImageRecomputeStatus,
  listModels,
  ModelEvaluationResponse,
  ModelItem,
  ModelsResponse,
  ProviderId,
  ProviderStatusItem,
  startModelEvaluation,
} from "../api/models";
import { ZH_TW } from "../i18n/zh-TW";
import { useProviderKeyActions } from "./useProviderKeyActions";

export type SourceTab = "local" | "cloud";
export type TextEmbTab = "nvidia" | "google" | "local";

export function useModelsPage() {
  const [providers, setProviders] = useState<ProviderStatusItem[]>([]);
  const [modelsData, setModelsData] = useState<ModelsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [sourceTab, setSourceTab] = useState<SourceTab>("local");
  const [providerTab, setProviderTab] = useState<ProviderId>("anthropic");
  const [selectedModelId, setSelectedModelId] = useState<number | null>(null);

  const [evalData, setEvalData] = useState<ModelEvaluationResponse | null>(null);
  const [evalLoading, setEvalLoading] = useState(false);
  const [evalError, setEvalError] = useState<string | null>(null);
  const [activatingId, setActivatingId] = useState<number | null>(null);

  const [pickedImageId, setPickedImageId] = useState<number | null>(null);
  const [recomputeStatus, setRecomputeStatus] = useState<ImageRecomputeStatus | null>(null);
  const [featureError, setFeatureError] = useState<string | null>(null);
  const [textEmbTab, setTextEmbTab] = useState<TextEmbTab>("nvidia");

  const evalReqSeq = useRef(0);

  const fetchAll = useCallback(async (preserveSelection = true) => {
    setLoading(true);
    setLoadError(null);
    try {
      const [provRes, modRes, recRes] = await Promise.all([
        getProviders(),
        listModels(),
        getImageRecomputeStatus(),
      ]);
      setProviders(provRes.items);
      setModelsData(modRes);
      setRecomputeStatus(recRes);

      const chatModels = modRes.items.filter((m) => m.kind === "chat");
      setSelectedModelId((prev) => {
        if (preserveSelection && prev !== null && chatModels.some((m) => m.model_id === prev)) {
          return prev;
        }
        if (modRes.active_chat_model && chatModels.some((m) => m.model_id === modRes.active_chat_model?.model_id)) {
          return modRes.active_chat_model.model_id;
        }
        return chatModels[0]?.model_id ?? null;
      });
      if (modRes.active_image_model) {
        setPickedImageId((prev) => prev ?? modRes.active_image_model!.model_id);
      }
    } catch (err) {
      setLoadError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally {
      setLoading(false);
    }
  }, []);

  const keyActions = useProviderKeyActions({
    sourceTab,
    providerTab,
    providers,
    setProviders,
    fetchAll,
  });

  useEffect(() => {
    void fetchAll(false);
  }, [fetchAll]);

  const fetchEvaluation = useCallback(async (modelId: number, isPoll = false) => {
    const seq = ++evalReqSeq.current;
    if (!isPoll) {
      setEvalLoading(true);
      setEvalError(null);
    }
    try {
      const res = await getModelEvaluation(modelId, isPoll);
      if (evalReqSeq.current === seq) setEvalData(res);
    } catch (err) {
      if (evalReqSeq.current === seq && !isPoll) {
        setEvalError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
      }
    } finally {
      if (evalReqSeq.current === seq && !isPoll) setEvalLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedModelId === null) {
      setEvalData(null);
      return;
    }
    void fetchEvaluation(selectedModelId, false);
  }, [selectedModelId, fetchEvaluation]);

  useEffect(() => {
    if (!evalData?.running || selectedModelId === null) return;
    const timer = window.setInterval(() => {
      void fetchEvaluation(selectedModelId, true);
      void listModels({ poll: true }).then(setModelsData).catch(() => {});
    }, 2500);
    return () => window.clearInterval(timer);
  }, [evalData?.running, selectedModelId, fetchEvaluation]);

  useEffect(() => {
    if (!recomputeStatus?.in_progress) return;
    const timer = window.setInterval(() => {
      void getImageRecomputeStatus(true).then((st) => {
        setRecomputeStatus(st);
        if (!st.in_progress) void fetchAll(true);
      }).catch(() => {});
    }, 1500);
    return () => window.clearInterval(timer);
  }, [recomputeStatus?.in_progress, fetchAll]);

  const visibleChatModels = useMemo(() => {
    if (!modelsData) return [];
    return modelsData.items.filter((m) => {
      if (m.kind !== "chat") return false;
      return sourceTab === "local" ? m.provider === null : m.provider === providerTab;
    });
  }, [modelsData, sourceTab, providerTab]);

  useEffect(() => {
    if (visibleChatModels.length === 0) return;
    if (!visibleChatModels.some((m) => m.model_id === selectedModelId)) {
      const activeInGroup = visibleChatModels.find((m) => m.is_active);
      setSelectedModelId((activeInGroup ?? visibleChatModels[0]).model_id);
    }
  }, [visibleChatModels, selectedModelId]);

  const selectedModel: ModelItem | null = useMemo(() => {
    if (!modelsData || selectedModelId === null) return null;
    return modelsData.items.find((m) => m.model_id === selectedModelId) ?? null;
  }, [modelsData, selectedModelId]);

  const handleUseModel = async (modelId: number) => {
    setActivatingId(modelId);
    setEvalError(null);
    try {
      await activateModel(modelId, false);
      await fetchAll(true);
    } catch (err) {
      setEvalError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally {
      setActivatingId(null);
    }
  };

  const handleStartEval = async (modelId: number) => {
    setEvalError(null);
    try {
      await startModelEvaluation(modelId, true);
      await fetchEvaluation(modelId);
    } catch (err) {
      setEvalError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    }
  };

  const handleApplyImageModel = async () => {
    if (pickedImageId === null) return;
    setFeatureError(null);
    try {
      await activateModel(pickedImageId, true);
      setRecomputeStatus(await getImageRecomputeStatus());
    } catch (err) {
      setFeatureError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    }
  };

  const handleCancelImageModel = () => {
    if (modelsData?.active_image_model) {
      setPickedImageId(modelsData.active_image_model.model_id);
    }
    setFeatureError(null);
  };

  const handleActivateTextModel = async (modelId: number) => {
    setFeatureError(null);
    try {
      await activateModel(modelId, false);
      await fetchAll(true);
    } catch (err) {
      setFeatureError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    }
  };

  return {
    providers,
    modelsData,
    loading,
    loadError,
    sourceTab,
    setSourceTab: (next: SourceTab) => {
      setSourceTab(next);
      keyActions.setKeyError(null);
      keyActions.setListError(null);
    },
    providerTab,
    setProviderTab: (next: ProviderId) => {
      setProviderTab(next);
      keyActions.resetKeyUi();
    },
    visibleChatModels,
    selectedModel,
    selectedModelId,
    setSelectedModelId,
    evalData,
    evalLoading,
    evalError,
    activatingId,
    pickedImageId,
    setPickedImageId,
    recomputeStatus,
    featureError,
    textEmbTab,
    setTextEmbTab,
    fetchAll,
    handleUseModel,
    handleStartEval,
    handleApplyImageModel,
    handleCancelImageModel,
    handleActivateTextModel,
    ...keyActions,
  };
}
