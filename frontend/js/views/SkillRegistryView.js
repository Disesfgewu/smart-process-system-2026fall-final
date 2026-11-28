import { badgeClassForRisk, buildTable, byId, el, formatNum } from "../dom.js";

export class SkillRegistryView {
  constructor(store) {
    this.store = store;
    this.els = {
      skillsCountMeta: byId("skills-count-meta"),
      skillsContainer: byId("skills-container"),
      skillPreviewMd: byId("skill-preview-md"),
    };

    this.store.subscribe(() => this.render(), "skills");
    this.store.subscribe(() => this.renderPreview(), "skillPreview");
  }

  renderPreview() {
    const expanded = this.store.expandedSkillName;
    if (!expanded) {
      this.els.skillPreviewMd.style.display = "none";
      return;
    }
    const skill = this.store.skills.find((s) => s.spec.name === expanded);
    if (!skill) {
      this.els.skillPreviewMd.style.display = "none";
      return;
    }
    this.els.skillPreviewMd.textContent = skill.body_md;
    this.els.skillPreviewMd.style.display = "block";
  }

  render() {
    const skills = this.store.skills;
    this.els.skillsCountMeta.textContent = skills.length + " 個現行技能";

    if (skills.length === 0) {
      this.els.skillsContainer.replaceChildren(
        el("div", "empty-note", "尚無已發佈 Skill")
      );
      this.els.skillPreviewMd.style.display = "none";
      return;
    }

    const rows = skills.map((skill) => {
      const isNew = this.store.newlyPublishedSkillIds.has(skill.skill_id);
      const tr = el(
        "tr",
        "skill-row-clickable" + (isNew ? " skill-row-new" : "")
      );

      const nameTd = el("td", "mono");
      nameTd.appendChild(el("span", "", skill.spec.name));
      if (isNew) {
        nameTd.appendChild(document.createTextNode(" "));
        nameTd.appendChild(el("span", "badge badge-teal", "新發佈"));
      }
      tr.appendChild(nameTd);
      tr.appendChild(el("td", "mono", "v" + skill.spec.version));
      tr.appendChild(el("td", "mono", skill.spec.process_type || "通用"));
      tr.appendChild(el("td", "mono", formatNum(skill.cp_score, 2)));

      const riskTd = el("td");
      riskTd.appendChild(
        el("span", badgeClassForRisk(skill.spec.risk_level), skill.spec.risk_level)
      );
      tr.appendChild(riskTd);

      tr.addEventListener("click", () => {
        this.store.toggleExpandedSkill(skill.spec.name);
      });

      return tr;
    });

    const table = buildTable(
      ["技能名稱", "版本", "製程", "CP 分數", "風險等級"],
      rows
    );
    this.els.skillsContainer.replaceChildren(table);
    this.renderPreview();
  }
}
