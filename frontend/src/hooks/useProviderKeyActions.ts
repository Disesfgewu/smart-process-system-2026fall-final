import { useState } from "react";
import { ApiClientError } from "../api/client";
import {
  deleteProviderKey,
  getProviders,
  ProviderId,
  ProviderStatusItem,
  refreshLocalModels,
  refreshProviderModels,
  saveProviderKey,
} from "../api/models";
import { ZH_TW } from "../i18n/zh-TW";

export function useProviderKeyActions(params: {
  sourceTab: "local" | "cloud";
  providerTab: ProviderId;
  providers: ProviderStatusItem[];
  setProviders: (items: ProviderStatusItem[]) => void;
  fetchAll: (preserveSelection: boolean) => Promise<void>;
}) {
  const { sourceTab, providerTab, setProviders, fetchAll } = params;
  const [keyInput, setKeyInput] = useState("");
  const [editingKeyProvider, setEditingKeyProvider] = useState<ProviderId | null>(null);
  const [keyBusy, setKeyBusy] = useState(false);
  const [keyError, setKeyError] = useState<string | null>(null);
  const [confirmRemoveProv, setConfirmRemoveProv] = useState<ProviderId | null>(null);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const resetKeyUi = () => {
    setKeyInput("");
    setKeyError(null);
    setListError(null);
    setConfirmRemoveProv(null);
    setEditingKeyProvider(null);
  };

  const handleSaveAndLoadKey = async () => {
    setKeyBusy(true);
    setKeyError(null);
    setListError(null);
    try {
      await saveProviderKey(providerTab, keyInput);
      await refreshProviderModels(providerTab);
      setKeyInput("");
      setEditingKeyProvider(null);
      await fetchAll(false);
    } catch (err) {
      setKeyError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
      await getProviders().then((res) => setProviders(res.items)).catch(() => {});
    } finally {
      setKeyBusy(false);
    }
  };

  const handleRemoveKey = async (prov: ProviderId) => {
    setKeyBusy(true);
    setKeyError(null);
    try {
      await deleteProviderKey(prov);
      resetKeyUi();
      await fetchAll(false);
    } catch (err) {
      setKeyError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally {
      setKeyBusy(false);
    }
  };

  const handleRefreshList = async () => {
    setRefreshBusy(true);
    setListError(null);
    setKeyError(null);
    try {
      if (sourceTab === "local") await refreshLocalModels();
      else await refreshProviderModels(providerTab);
      await fetchAll(true);
    } catch (err) {
      setListError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally {
      setRefreshBusy(false);
    }
  };

  return {
    keyInput, setKeyInput, editingKeyProvider, setEditingKeyProvider,
    keyBusy, keyError, confirmRemoveProv, setConfirmRemoveProv,
    refreshBusy, listError, setKeyError, setListError,
    resetKeyUi, handleSaveAndLoadKey, handleRemoveKey, handleRefreshList,
  };
}
