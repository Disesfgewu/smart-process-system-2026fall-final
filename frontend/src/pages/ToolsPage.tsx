import { useCallback, useEffect, useState } from "react";
import { ApiClientError, HealthStatus } from "../api/client";
import {
  listSkills,
  listToolCalls,
  listTools,
  SkillItem,
  toggleTool,
  ToolCallItem,
  ToolItem,
} from "../api/tools";
import { RecentFailuresPanel } from "../components/RecentFailuresPanel";
import { SkillsWorkflowPanel } from "../components/SkillsWorkflowPanel";
import { ToolActionsPanel } from "../components/ToolActionsPanel";
import { ZH_TW } from "../i18n/zh-TW";

interface ToolsPageProps {
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
}

export function ToolsPage(_props: ToolsPageProps) {
  const copy = ZH_TW.toolsPage;
  const [tools, setTools] = useState<ToolItem[]>([]);
  const [failures, setFailures] = useState<ToolCallItem[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);

  const [toolsLoading, setToolsLoading] = useState<boolean>(true);
  const [failsLoading, setFailsLoading] = useState<boolean>(true);
  const [skillsLoading, setSkillsLoading] = useState<boolean>(true);

  const [toolsError, setToolsError] = useState<string | null>(null);
  const [failsError, setFailsError] = useState<string | null>(null);
  const [skillsError, setSkillsError] = useState<string | null>(null);

  const [togglingName, setTogglingName] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const loadTools = useCallback(async () => {
    setToolsLoading(true);
    setToolsError(null);
    try {
      const res = await listTools();
      setTools(res.items);
    } catch (err) {
      setToolsError(
        err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
      );
    } finally {
      setToolsLoading(false);
    }
  }, []);

  const loadFailures = useCallback(async () => {
    setFailsLoading(true);
    setFailsError(null);
    try {
      const res = await listToolCalls("failed", 1, 8);
      setFailures(res.items);
    } catch (err) {
      setFailsError(
        err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
      );
    } finally {
      setFailsLoading(false);
    }
  }, []);

  const loadSkills = useCallback(async () => {
    setSkillsLoading(true);
    setSkillsError(null);
    try {
      const res = await listSkills();
      setSkills(res.items);
    } catch (err) {
      setSkillsError(
        err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
      );
    } finally {
      setSkillsLoading(false);
    }
  }, []);

  useEffect(() => {
    void Promise.all([loadTools(), loadFailures(), loadSkills()]);
  }, [loadTools, loadFailures, loadSkills]);

  const handleToggleTool = async (toolName: string, nextEnabled: boolean) => {
    setTogglingName(toolName);
    setActionError(null);
    try {
      const updated = await toggleTool(toolName, nextEnabled);
      setTools((prev) =>
        prev.map((item) => (item.tool_name === updated.tool_name ? updated : item))
      );
    } catch (err) {
      setActionError(
        err instanceof ApiClientError ? err.message : copy.toggleFailed
      );
    } finally {
      setTogglingName(null);
    }
  };

  return (
    <div className="page-wrap">
      <header className="page-header">
        <h1 className="page-title">{copy.title}</h1>
      </header>

      <div className="tools-top-grid">
        <ToolActionsPanel
          tools={tools}
          loading={toolsLoading}
          errorMsg={toolsError}
          togglingName={togglingName}
          actionError={actionError}
          onRetry={() => void loadTools()}
          onConfirmToggle={(name, enabled) => void handleToggleTool(name, enabled)}
        />
        <RecentFailuresPanel
          failures={failures}
          loading={failsLoading}
          errorMsg={failsError}
          onRetry={() => void loadFailures()}
        />
      </div>

      <SkillsWorkflowPanel
        skills={skills}
        loading={skillsLoading}
        errorMsg={skillsError}
        onRetry={() => void loadSkills()}
      />
    </div>
  );
}
