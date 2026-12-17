import { useCallback, useEffect, useState } from "react";
import { ApiClientError, getHealth, HealthStatus } from "./api/client";
import { Sidebar } from "./components/Sidebar";
import { PageKey, ZH_TW } from "./i18n/zh-TW";
import { CandidatesPage } from "./pages/CandidatesPage";
import { ChatPage } from "./pages/ChatPage";
import { ClassesPage } from "./pages/ClassesPage";
import { DatasetsPage } from "./pages/DatasetsPage";
import { InspectionsPage } from "./pages/InspectionsPage";
import { ModelsPage } from "./pages/ModelsPage";
import { OrdersPage } from "./pages/OrdersPage";
import { ToolsPage } from "./pages/ToolsPage";

function readPageFromHash(): PageKey {
  const raw = window.location.hash.replace(/^#\/?/, "");
  if (
    raw === "chat" ||
    raw === "classes" ||
    raw === "candidates" ||
    raw === "inspections" ||
    raw === "orders" ||
    raw === "datasets" ||
    raw === "tools" ||
    raw === "models"
  ) {
    return raw;
  }
  return "chat";
}

export function App() {
  const [currentPage, setCurrentPage] = useState<PageKey>(readPageFromHash);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthLoading, setHealthLoading] = useState<boolean>(true);
  const [healthError, setHealthError] = useState<string | null>(null);

  const loadHealth = useCallback(async (poll = false) => {
    if (!poll) {
      setHealthLoading(true);
    }
    try {
      const data = await getHealth(poll);
      setHealth(data);
      setHealthError(null);
    } catch (err) {
      const msg =
        err instanceof ApiClientError ? err.message : ZH_TW.status.disconnected;
      setHealth(null);
      setHealthError(msg);
    } finally {
      setHealthLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadHealth(false);
    const timer = window.setInterval(() => {
      void loadHealth(true);
    }, 15000);
    return () => window.clearInterval(timer);
  }, [loadHealth]);

  useEffect(() => {
    const onHashChange = () => setCurrentPage(readPageFromHash());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const handleSelectPage = (page: PageKey) => {
    setCurrentPage(page);
    window.location.hash = `#/${page}`;
  };

  const pageProps = {
    health,
    healthLoading,
    healthError,
    onRetryHealth: () => void loadHealth(false),
  };

  return (
    <div className="app-shell">
      <Sidebar
        currentPage={currentPage}
        onSelectPage={handleSelectPage}
        health={health}
        healthError={healthError}
        onRetryHealth={() => void loadHealth(false)}
      />
      <main className="main-area">
        {currentPage === "chat" && (
          <ChatPage {...pageProps} onNavigatePage={handleSelectPage} />
        )}
        {currentPage === "classes" && (
          <ClassesPage {...pageProps} onNavigatePage={handleSelectPage} />
        )}
        {currentPage === "candidates" && (
          <CandidatesPage
            {...pageProps}
            onNavigatePage={handleSelectPage}
            onRefreshHealth={() => void loadHealth(true)}
          />
        )}
        {currentPage === "inspections" && (
          <InspectionsPage {...pageProps} onNavigatePage={handleSelectPage} />
        )}
        {currentPage === "orders" && <OrdersPage {...pageProps} />}
        {currentPage === "datasets" && (
          <DatasetsPage {...pageProps} onRefreshHealth={() => void loadHealth(true)} />
        )}
        {currentPage === "tools" && <ToolsPage {...pageProps} />}
        {currentPage === "models" && <ModelsPage {...pageProps} />}
      </main>
    </div>
  );
}

export default App;
