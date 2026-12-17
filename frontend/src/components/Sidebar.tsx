import { HealthStatus } from "../api/client";
import { PageKey, ZH_TW } from "../i18n/zh-TW";

interface SidebarProps {
  currentPage: PageKey;
  onSelectPage: (page: PageKey) => void;
  health: HealthStatus | null;
  healthError: string | null;
  onRetryHealth: () => void;
}

const PRIMARY_PAGES: PageKey[] = ["chat", "classes", "candidates", "inspections", "orders"];
const MANAGEMENT_PAGES: PageKey[] = ["datasets", "tools", "models"];

function NavIcon({ page }: { page: PageKey }) {
  switch (page) {
    case "chat":
      return (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
        </svg>
      );
    case "classes":
      return (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="3" y="3" width="7" height="7" rx="1" />
          <rect x="14" y="3" width="7" height="7" rx="1" />
          <rect x="3" y="14" width="7" height="7" rx="1" />
          <rect x="14" y="14" width="7" height="7" rx="1" />
        </svg>
      );
    case "candidates":
      return (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.5-2.5z" />
        </svg>
      );
    case "inspections":
      return (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
          <path d="M14 2v6h6M8 13h8M8 17h5" />
        </svg>
      );
    case "orders":
      return (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="5" y="3" width="14" height="18" rx="2" />
          <path d="M9 3v2h6V3M9 10h6M9 14h6M9 18h3" />
        </svg>
      );
    case "datasets":
      return (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <ellipse cx="12" cy="5" rx="8" ry="3" />
          <path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" />
        </svg>
      );
    case "tools":
      return (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
        </svg>
      );
    case "models":
      return (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M3 3v18h18" />
          <path d="M7 15v3M12 10v8M17 6v12" />
        </svg>
      );
  }
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "--:--";
  }
  return date.toLocaleTimeString("zh-TW", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function Sidebar({
  currentPage,
  onSelectPage,
  health,
  healthError,
  onRetryHealth,
}: SidebarProps) {
  const pendingCount = health?.pending_candidates ?? 0;

  return (
    <nav className="sidebar" aria-label={ZH_TW.nav.ariaLabel}>
      <div className="brand">
        <div className="brand-icon">
          <svg
            className="brand-icon-svg"
            width="20"
            height="20"
            viewBox="0 0 24 24"
            fill="none"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <circle cx="12" cy="12" r="3" />
            <path d="M3 8V5a2 2 0 0 1 2-2h3M16 3h3a2 2 0 0 1 2 2v3M21 16v3a2 2 0 0 1-2 2h-3M8 21H5a2 2 0 0 1-2-2v-3" />
          </svg>
        </div>
        <div className="brand-title">{ZH_TW.appName}</div>
      </div>

      <div className="nav-list">
        {PRIMARY_PAGES.map((page) => {
          const isCurrent = currentPage === page;
          return (
            <button
              key={page}
              type="button"
              className="nav-item"
              aria-current={isCurrent ? "page" : undefined}
              onClick={() => onSelectPage(page)}
            >
              <NavIcon page={page} />
              <span>{ZH_TW.nav.items[page]}</span>
              {page === "candidates" && pendingCount > 0 ? (
                <span className="nav-badge">{pendingCount}</span>
              ) : null}
            </button>
          );
        })}

        <div className="nav-group-label">{ZH_TW.nav.groupManagement}</div>

        {MANAGEMENT_PAGES.map((page) => {
          const isCurrent = currentPage === page;
          return (
            <button
              key={page}
              type="button"
              className="nav-item"
              aria-current={isCurrent ? "page" : undefined}
              onClick={() => onSelectPage(page)}
            >
              <NavIcon page={page} />
              <span>{ZH_TW.nav.items[page]}</span>
            </button>
          );
        })}
      </div>

      <div className="sidebar-footer">
        {health?.active_dataset ? (
          <button
            type="button"
            className="sidebar-dataset-link"
            onClick={() => onSelectPage("datasets")}
          >
            {ZH_TW.datasetsPage.activeIndicator}
            <strong>{health.active_dataset.name}</strong>
          </button>
        ) : null}
        {healthError ? (
          <>
            <div className="sidebar-status-row">
              <span className="status-dot-error" aria-hidden="true" />
              <span>{healthError}</span>
            </div>
            <button type="button" className="btn-secondary" onClick={onRetryHealth}>
              {ZH_TW.status.retry}
            </button>
          </>
        ) : health ? (
          <div className="sidebar-status-row">
            <span className="live" aria-hidden="true" />
            <span>
              {ZH_TW.status.lastUpdatedPrefix} {formatTime(health.updated_at)}
            </span>
          </div>
        ) : (
          <div className="sidebar-status-row">
            <span className="live" aria-hidden="true" />
            <span>{ZH_TW.status.loading}</span>
          </div>
        )}
      </div>
    </nav>
  );
}
