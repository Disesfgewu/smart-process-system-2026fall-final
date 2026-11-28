import { formatNum, slugPreview } from "./dom.js";

const RUN_MODES = Object.freeze({
  inspect: { status: "檢驗執行中", title: "檢驗任務" },
  distill: { status: "蒸餾執行中", title: "蒸餾任務" },
  ticket: { status: "維修工單申請中", title: "維修工單" },
  revise: { status: "技能修訂審核中", title: "技能修訂（Prompt 訓練）" },
});

export class RunStreamController {
  constructor({ api, store, views, onRunSettled, onRunError }) {
    this.api = api;
    this.store = store;
    this.views = views;
    this.onRunSettled = onRunSettled;
    this.onRunError = onRunError;
  }

  close() {
    this.api.closeActiveStream();
  }

  _buildFinishStrategies(runSessionId, context) {
    return {
      distill: (payload) => {
        const published = Boolean(payload.published);
        const targetSlug = slugPreview(context.defectName);
        this.store.updateSessionDag(runSessionId, (rec) => {
          rec.dagNodeStates.set(targetSlug, published ? "done" : "error");
        });
        this.store.setGlobalStatus(
          published ? "蒸餾完成並已發佈" : "蒸餾結束（未發佈）",
          published ? "done" : "error"
        );
        this.views.distill.setFeedback(
          published
            ? "新 Skill 已發佈，請選擇另一張同類待測圖進行檢驗！"
            : "未發佈新 Skill（審核拒絕、逾時或安全掃描未通過）。",
          published ? "ok" : "err"
        );
      },
      ticket: (payload) => {
        const opened = Boolean(payload.opened);
        const ticketId = payload.ticket_id || "";
        this.store.setGlobalStatus(
          opened ? "維修工單已開立" : "維修工單未開立",
          opened ? "done" : "error"
        );
        this.views.ticket.setFeedback(
          opened
            ? "已開立維修工單（ticket_id: " + ticketId + "）"
            : "未開立維修工單：" +
                (payload.reason || "審核拒絕、逾時或安全掃描未通過"),
          opened ? "ok" : "err"
        );
        if (opened) {
          this.views.chat.appendMessage(
            "維修工單已開立 · " + context.assetCode,
            "工單編號：" + ticketId + "\n摘要：" + (context.summary || ""),
            "msg-assistant"
          );
        }
      },
      revise: (payload) => {
        const published = Boolean(payload.published);
        this.store.setGlobalStatus(
          published ? "新版技能已發佈" : "技能修訂結束（未發佈）",
          published ? "done" : "error"
        );
        if (!published) {
          this.views.chat.appendSystemMessage(
            "未發佈 " + (context.skillName || "") + " 新版（審核拒絕、逾時或安全掃描未通過）。",
            true
          );
        }
      },
      inspect: () => {
        this.store.setGlobalStatus("檢驗完成", "done");
      },
    };
  }

  _buildEventHandlers(mode, context, logBox) {
    const runSessionId = context.sessionId;
    const finishStrategies = this._buildFinishStrategies(runSessionId, context);

    return {
      run_started: (ev, payload) => {
        logBox.addLine(
          "#" + ev.seq + " run_started (" + (payload.mode || mode) + ")"
        );
        if (mode !== "distill") return;
        const targetSlug = slugPreview(context.defectName);
        const reqs = Array.isArray(context.requires) ? context.requires : [];
        this.store.updateSessionDag(runSessionId, (rec) => {
          rec.dagNodes = [
            ...reqs.map((r) => ({
              name: r,
              version: "已發佈",
              risk_level: "L0",
              has_exemplar: false,
            })),
            {
              name: targetSlug,
              version: "draft",
              risk_level: "L2",
              has_exemplar: true,
            },
          ];
          rec.dagEdges = reqs.map((r) => [targetSlug, r]);
          rec.dagNodeStates = new Map();
          rec.dagNodeVerdicts = new Map();
          for (const r of reqs) rec.dagNodeStates.set(r, "done");
          rec.dagNodeStates.set(targetSlug, "running");
        });
      },

      skills_selected: (ev, payload) => {
        let names = [];
        this.store.updateSessionDag(runSessionId, (rec) => {
          rec.dagNodes = Array.isArray(payload.nodes) ? payload.nodes : [];
          rec.dagEdges = Array.isArray(payload.edges) ? payload.edges : [];
          rec.dagNodeStates = new Map();
          rec.dagNodeVerdicts = new Map();
          for (const n of rec.dagNodes) rec.dagNodeStates.set(n.name, "idle");
          names = rec.dagNodes.map((n) => n.name);
        });
        logBox.addLine("#" + ev.seq + " skills_selected: " + names.join(" → "));
      },

      node_started: (ev, payload) => {
        if (payload.skill) {
          this.store.updateSessionDag(runSessionId, (rec) => {
            rec.dagNodeStates.set(payload.skill, "running");
          });
        }
        logBox.addLine("#" + ev.seq + " node_started: " + (payload.skill || "-"));
      },

      tool_call: (ev, payload) => {
        logBox.addLine(
          "#" +
            ev.seq +
            " tool_call: " +
            payload.tool +
            " [" +
            (payload.risk_level || "L0") +
            "]"
        );
      },

      tool_result: (ev, payload) => {
        logBox.addLine(
          "#" +
            ev.seq +
            " tool_result: " +
            payload.tool +
            (payload.ok ? " (OK)" : " (ERR)")
        );
        if (
          payload.ok &&
          payload.tool === "query_sensor_and_rag" &&
          payload.result
        ) {
          this.store.updateSessionEvidence(runSessionId, (rec) => {
            rec.sensor = payload.result.sensor || null;
            if (Array.isArray(payload.result.hits)) {
              rec.citations = payload.result.hits;
            }
          });
        } else if (
          payload.ok &&
          payload.tool === "oneshot_visual_locate" &&
          payload.result &&
          payload.result.overlay_uri
        ) {
          this.store.updateSessionEvidence(runSessionId, (rec) => {
            rec.overlay = payload.result;
          });
        }
      },

      node_finished: (ev, payload) => {
        if (payload.locate) {
          this.store.updateSessionEvidence(runSessionId, (rec) => {
            rec.locate = Object.assign({}, payload.locate, {
              visual_check: payload.visual_check || null,
              skill: payload.skill || null,
            });
          });
        }
        if (payload.skill) {
          this.store.updateSessionDag(runSessionId, (rec) => {
            rec.dagNodeStates.set(payload.skill, "done");
            if (payload.verdict) {
              rec.dagNodeVerdicts.set(payload.skill, payload.verdict);
            }
          });
        }
        logBox.addLine(
          "#" +
            ev.seq +
            " node_finished: " +
            (payload.skill || "-") +
            (payload.verdict ? " → " + payload.verdict : "")
        );
      },

      approval_required: (ev, payload) => {
        this.store.setGlobalStatus("等待 L2 人工核准", "waiting");
        if (mode === "distill") {
          const targetSlug = slugPreview(context.defectName);
          this.store.updateSessionDag(runSessionId, (rec) => {
            rec.dagNodeStates.set(targetSlug, "waiting");
          });
        }
        logBox.addLine(
          "#" + ev.seq + " approval_required: 等待核准 " + payload.approval_id
        );
        this.views.reviewCard.show(payload);
      },

      approval_resolved: (ev, payload) => {
        const approved = Boolean(payload.approved);
        logBox.addLine(
          "#" + ev.seq + " approval_resolved: " + (approved ? "已核准" : "已拒絕")
        );
        this.views.reviewCard.resolve(approved);
        if (mode === "distill") {
          const targetSlug = slugPreview(context.defectName);
          this.store.updateSessionDag(runSessionId, (rec) => {
            rec.dagNodeStates.set(targetSlug, approved ? "running" : "error");
          });
        }
      },

      skill_published: (ev, payload) => {
        this.store.markSkillPublished(payload.skill_id);
        const specName =
          (payload.spec && payload.spec.name) || slugPreview(context.defectName);
        const specVer = (payload.spec && payload.spec.version) || "";
        this.store.updateSessionDag(runSessionId, (rec) => {
          rec.dagNodeStates.set(specName, "done");
        });
        logBox.addLine(
          "#" + ev.seq + " skill_published: " + specName + " v" + specVer
        );
        this.views.chat.appendMessage(
          "技能發佈完成",
          "已熱發佈新技能 " +
            specName +
            " v" +
            specVer +
            "（CP 分數 " +
            formatNum(payload.cp_score, 2) +
            "）。",
          "msg-assistant"
        );
      },

      answer: (_ev, payload) => {
        this.store.updateSessionEvidence(runSessionId, (rec) => {
          rec.verdict = payload.verdict || null;
          if (payload.detection && payload.detection.overlay_uri) {
            rec.overlay = payload.detection;
          }
          if (payload.detection) {
            rec.locate = payload.detection;
          }
          rec.sensor = payload.sensor || rec.sensor;
          rec.citations = Array.isArray(payload.citations)
            ? payload.citations
            : [];
        });

        const skillsUsed =
          Array.isArray(payload.skill_names) && payload.skill_names.length > 0
            ? "使用技能：" + payload.skill_names.join(", ")
            : "使用技能：無";
        this.views.chat.appendMessage(
          "檢驗判定 · " + context.assetCode + " · " + skillsUsed,
          payload.text || "",
          "msg-assistant",
          payload.verdict
        );
      },

      run_finished: async (ev, payload) => {
        logBox.addLine("#" + ev.seq + " run_finished");
        this.close();
        this.store.setBusy(false);
        const finishFn = finishStrategies[mode] || finishStrategies.inspect;
        finishFn(payload);
        if (this.onRunSettled) {
          await this.onRunSettled(runSessionId);
        }
      },

      error: async (ev, payload) => {
        const errMsg =
          (payload.error_type || "Error") +
          ": " +
          (payload.message || "未知錯誤");
        logBox.addLine("#" + ev.seq + " error: " + errMsg);
        this.views.chat.appendSystemMessage("執行中斷：" + errMsg, true);
        this.close();
        this.store.setBusy(false);
        this.store.setGlobalStatus("執行失敗", "error");
        if (this.onRunError) {
          await this.onRunError();
        }
      },
    };
  }

  connect(runId, mode, context) {
    const modeMeta = RUN_MODES[mode] || RUN_MODES.inspect;
    this.close();
    this.store.setBusy(true);
    this.store.setGlobalStatus(modeMeta.status, "running");

    const logBox = this.views.chat.createRunLogBox(
      modeMeta.title +
        " · " +
        context.assetCode +
        " · run " +
        String(runId).slice(0, 8)
    );
    const handlers = this._buildEventHandlers(mode, context, logBox);

    this.api.subscribeRunEvents(runId, {
      onEvent: (ev) => {
        const handler = handlers[ev.type];
        if (handler) handler(ev, ev.payload || {});
      },
      onError: () => {
        if (this.store.isRunning) {
          this.close();
          this.store.setBusy(false);
          this.store.setGlobalStatus("串流已中斷", "error");
        }
      },
    });
  }
}
