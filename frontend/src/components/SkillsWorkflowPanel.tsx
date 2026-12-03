import { SkillItem } from "../api/tools";
import { ZH_TW } from "../i18n/zh-TW";

interface SkillsWorkflowPanelProps {
  skills: SkillItem[];
  loading: boolean;
  errorMsg: string | null;
  onRetry: () => void;
}

export function SkillsWorkflowPanel({
  skills,
  loading,
  errorMsg,
  onRetry,
}: SkillsWorkflowPanelProps) {
  const copy = ZH_TW.toolsPage;

  return (
    <section className="glass skills-card-section" aria-label={copy.skillsAria}>
      <h2 className="tools-section-heading">{copy.skillsTitle}</h2>
      <p className="tools-section-sub">{copy.skillsSubtitle}</p>

      {errorMsg ? (
        <div className="error-banner" role="alert">
          <div>
            <strong>{ZH_TW.errors.networkTitle}</strong>
            <div className="text-secondary">{errorMsg}</div>
          </div>
          <button type="button" className="btn-secondary" onClick={onRetry}>
            {ZH_TW.status.retryLoad}
          </button>
        </div>
      ) : null}

      {loading && skills.length === 0 ? (
        <p className="text-secondary">{ZH_TW.status.loadingData}</p>
      ) : null}

      {!loading && !errorMsg && skills.length === 0 ? (
        <div className="inner-panel">
          <strong className="skill-workflow-title">{copy.emptySkillsTitle}</strong>
          <p className="text-muted card-body-copy">{copy.emptySkillsDesc}</p>
        </div>
      ) : null}

      <div className="skills-grid">
        {skills.map((skill) => (
          <article key={skill.skill_id} className="skill-workflow-card">
            <h3 className="skill-workflow-title">{skill.display_name}</h3>
            <p className="skill-workflow-when">{skill.when_to_use}</p>
            <ol className="skill-step-list">
              {skill.steps.map((step, idx) => (
                <li key={`${skill.skill_id}-${idx}`} className="skill-step-item">
                  {step}
                </li>
              ))}
            </ol>
          </article>
        ))}
      </div>
    </section>
  );
}
