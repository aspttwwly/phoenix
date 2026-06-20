(() => {
  if (!window.React || !window.ReactDOM) {
    document.getElementById("root").innerHTML =
      '<div class="boot error">React runtime could not load. Check network access or vendor React locally.</div>';
    return;
  }

  const h = React.createElement;
  const { useEffect, useMemo, useRef, useState } = React;

  const STATUS_CLASS = {
    ok: "ok",
    complete: "ok",
    completed: "ok",
    verified: "ok",
    running: "running",
    active: "running",
    queued: "queued",
    pending: "pending",
    waiting_for_approval: "pending",
    not_evaluated: "pending",
    empty: "pending",
    incomplete: "blocked",
    blocked: "blocked",
    semantic_review_blocked: "blocked",
    failed: "blocked",
    error: "blocked",
    skipped: "skipped",
  };
  const CARD_LAYOUT_KEY = "phoenix.web.cardLayout.v1";
  const GRAPH_VIEW_KEY = "phoenix.web.graphView.v1";

  function statusClass(value) {
    return STATUS_CLASS[String(value || "").toLowerCase()] || "neutral";
  }

  function asArray(value) {
    return Array.isArray(value) ? value : [];
  }

  function text(value, fallback = "-") {
    const clean = String(value ?? "").trim();
    return clean || fallback;
  }

  function pct(value) {
    const num = Number(value || 0);
    if (!Number.isFinite(num)) return "0%";
    return `${num.toFixed(num % 1 === 0 ? 0 : 1)}%`;
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, Number(value) || 0));
  }

  function readLocalJson(key, fallback) {
    try {
      const raw = window.localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_err) {
      return fallback;
    }
  }

  function writeLocalJson(key, value) {
    try {
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch (_err) {
      // Local storage may be unavailable in restricted browser contexts.
    }
  }

  async function apiJson(url, options) {
    const response = await fetch(url, options);
    const payload = await response.json();
    if (!response.ok) {
      throw new Error(payload.error || `HTTP ${response.status}`);
    }
    return payload;
  }

  function Pill({ value, tone, label }) {
    const clean = text(value);
    return h("span", { className: `pill ${tone || statusClass(clean)}` }, label ? `${label}: ${clean}` : clean);
  }

  function Metric({ label, value, tone }) {
    return h(
      "div",
      { className: `metric ${tone || ""}` },
      h("span", { className: "metric-label" }, label),
      h("strong", null, value),
    );
  }

  function SectionTitle({ title, right }) {
    return h(
      "div",
      { className: "section-title" },
      h("h2", null, title),
      right ? h("div", { className: "section-actions" }, right) : null,
    );
  }

  function readCardLayout(cardId) {
    const all = readLocalJson(CARD_LAYOUT_KEY, {});
    return all && typeof all[cardId] === "object" ? all[cardId] : {};
  }

  function writeCardLayout(cardId, value) {
    const all = readLocalJson(CARD_LAYOUT_KEY, {});
    all[cardId] = value;
    writeLocalJson(CARD_LAYOUT_KEY, all);
  }

  function MovableCard({ id, className, children }) {
    const cardRef = useRef(null);
    const dragRef = useRef(null);
    const [layout, setLayout] = useState(() => readCardLayout(id));
    const [dragging, setDragging] = useState(false);

    function persist(next) {
      setLayout(next);
      writeCardLayout(id, next);
    }

    function startDrag(event) {
      if (event.button !== 0) return;
      const start = {
        x: Number(layout.x || 0),
        y: Number(layout.y || 0),
        pointerX: event.clientX,
        pointerY: event.clientY,
      };
      dragRef.current = start;
      setDragging(true);
      event.currentTarget.setPointerCapture(event.pointerId);
      event.preventDefault();
    }

    function moveDrag(event) {
      const start = dragRef.current;
      if (!start) return;
      const next = {
        ...layout,
        x: clamp(start.x + event.clientX - start.pointerX, -420, Math.max(420, window.innerWidth - 160)),
        y: clamp(start.y + event.clientY - start.pointerY, -420, Math.max(420, window.innerHeight - 140)),
      };
      persist(next);
      event.preventDefault();
    }

    function stopDrag(event) {
      if (!dragRef.current) return;
      dragRef.current = null;
      setDragging(false);
      try {
        event.currentTarget.releasePointerCapture(event.pointerId);
      } catch (_err) {
        // Pointer capture may already be released by the browser.
      }
    }

    function resetCardLayout() {
      const all = readLocalJson(CARD_LAYOUT_KEY, {});
      delete all[id];
      writeLocalJson(CARD_LAYOUT_KEY, all);
      setLayout({});
    }

    useEffect(() => {
      const node = cardRef.current;
      if (!node) return undefined;
      const observer = new ResizeObserver((entries) => {
        const entry = entries[0];
        if (!entry) return;
        const rect = node.getBoundingClientRect();
        const width = Math.round(rect.width);
        const height = Math.round(rect.height);
        if (!width || !height) return;
        setLayout((current) => {
          if (Math.abs(Number(current.width || 0) - width) < 2 && Math.abs(Number(current.height || 0) - height) < 2) {
            return current;
          }
          const next = { ...current, width, height };
          writeCardLayout(id, next);
          return next;
        });
      });
      observer.observe(node);
      return () => observer.disconnect();
    }, [id]);

    const style = {
      transform: `translate(${Number(layout.x || 0)}px, ${Number(layout.y || 0)}px)`,
      width: layout.width ? `${layout.width}px` : undefined,
      height: layout.height ? `${layout.height}px` : undefined,
    };
    return h(
      "div",
      { ref: cardRef, className: `${className} resizable-card movable-card${dragging ? " dragging" : ""}`, style },
      h("button", {
        className: "card-move-handle",
        type: "button",
        title: "Drag to move. Double-click to reset this card.",
        "aria-label": "Move card",
        onPointerDown: startDrag,
        onPointerMove: moveDrag,
        onPointerUp: stopDrag,
        onPointerCancel: stopDrag,
        onDoubleClick: resetCardLayout,
      }),
      children,
    );
  }

  function App() {
    const [state, setState] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [selectedNode, setSelectedNode] = useState(null);
    const [actionResult, setActionResult] = useState(null);
    const [evidence, setEvidence] = useState(null);
    const [busyAction, setBusyAction] = useState("");

    async function loadState() {
      setLoading(true);
      setError("");
      try {
        const payload = await apiJson("/api/state");
        setState(payload);
        setSelectedNode((current) => {
          if (!current) return payload.graph?.nodes?.[0] || null;
          return payload.graph?.nodes?.find((node) => node.id === current.id) || payload.graph?.nodes?.[0] || null;
        });
      } catch (err) {
        setError(err.message || String(err));
      } finally {
        setLoading(false);
      }
    }

    async function runAction(name, label, body = {}) {
      setBusyAction(name);
      setActionResult(null);
      try {
        const payload = await apiJson(`/api/actions/${name}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        setActionResult({ label, payload });
        await loadState();
      } catch (err) {
        setActionResult({ label, payload: { ok: false, error: err.message || String(err) } });
      } finally {
        setBusyAction("");
      }
    }

    async function openEvidence(path) {
      if (!path) return;
      setEvidence({ path, loading: true });
      try {
        const payload = await apiJson(`/api/evidence?path=${encodeURIComponent(path)}`);
        setEvidence(payload);
      } catch (err) {
        setEvidence({ ok: false, path, error: err.message || String(err) });
      }
    }

    useEffect(() => {
      loadState();
    }, []);

    const latestVersion = state?.release?.official_version || state?.git?.latest_tag || "v2.9";
    const baselineVersion = state?.git?.previous_tag || "";

    return h(
      "div",
      { className: "app-shell" },
      h(Header, { state, loading, onRefresh: loadState }),
      error ? h("div", { className: "banner error" }, error) : null,
      h(
        "main",
        { className: "dashboard" },
        h(
          "section",
          { className: "left-rail" },
          h(MissionPanel, { state }),
          h(ModelPanel, { state }),
        ),
        h(
          "section",
          { className: "center-stage" },
          h(
            MovableCard,
            { id: "evidence-graph", className: "graph-panel" },
            h(SectionTitle, {
              title: "Evidence Graph",
              right: h(
                React.Fragment,
                null,
                h(
                  "button",
                  { className: "button", onClick: loadState, disabled: loading },
                  loading ? "Refreshing" : "Refresh",
                ),
                h(
                  "button",
                  {
                    className: "button",
                    onClick: () => runAction("release-preflight", "Release Preflight", { version: latestVersion }),
                    disabled: Boolean(busyAction),
                  },
                  busyAction === "release-preflight" ? "Running" : "Preflight",
                ),
                h(
                  "button",
                  {
                    className: "button primary",
                    onClick: () =>
                      runAction("generate-acceptance-dossier", "Acceptance Dossier", {
                        version: latestVersion,
                        baseline_version: baselineVersion,
                      }),
                    disabled: Boolean(busyAction),
                  },
                  busyAction === "generate-acceptance-dossier" ? "Writing" : "Acceptance Dossier",
                ),
              ),
            }),
            state
              ? h(EvidenceGraph, {
                  graph: state.graph,
                  selectedId: selectedNode?.id,
                  onSelect: setSelectedNode,
                })
              : h("div", { className: "skeleton graph-skeleton" }),
          ),
          h(
            "div",
            { className: "lower-grid" },
            h(NodeInspector, { node: selectedNode }),
            h(ActionResult, { result: actionResult, onEvidence: openEvidence }),
          ),
        ),
        h(
          "section",
          { className: "right-rail" },
          h(SemanticGatePanel, { state, onEvidence: openEvidence }),
          h(QueuePanel, {
            state,
            onGenerate: () => runAction("generate-queue-dossier", "Queue Dossier"),
            busy: busyAction === "generate-queue-dossier",
          }),
          h(ResearchPanel, { state }),
        ),
      ),
      h(EvidenceDock, { evidence, files: state?.evidence || [], onOpen: openEvidence, onClose: () => setEvidence(null) }),
    );
  }

  function Header({ state, loading, onRefresh }) {
    const git = state?.git || {};
    const release = state?.release || {};
    const dirty = git.dirty || {};
    const dirtyCount =
      asArray(dirty.release_relevant).length +
      asArray(dirty.local_only).length +
      asArray(dirty.runtime).length +
      asArray(dirty.other).length;
    return h(
      "header",
      { className: "topbar" },
      h(
        "div",
        { className: "brand-block" },
        h("div", { className: "brand-mark" }, "PX"),
        h(
          "div",
          null,
          h("h1", null, "Phoenix Web Command Center"),
          h("p", null, text(state?.root, "D:\\AI_APP\\model_committee")),
        ),
      ),
      h(
        "div",
        { className: "topbar-status" },
        h(Pill, { value: git.branch || "branch", tone: "neutral", label: "Branch" }),
        h(Pill, { value: git.head || "HEAD", tone: "neutral", label: "Head" }),
        h(Pill, { value: release.official_version || git.latest_tag || "v2.9", tone: "ok", label: "Anchor" }),
        h(Pill, { value: `${dirtyCount} dirty`, tone: dirtyCount ? "pending" : "ok" }),
        h("button", { className: "icon-button", onClick: onRefresh, disabled: loading, title: "Refresh state" }, "Reload"),
      ),
    );
  }

  function MissionPanel({ state }) {
    const release = state?.release || {};
    const autopilot = state?.autopilot?.config || {};
    const stage = state?.stage_plan?.latest || {};
    const activeStage = stage.active_stage || {};
    const acceptance = release.acceptance_preview || {};
    return h(
      MovableCard,
      { id: "mission-stack", className: "panel" },
      h(SectionTitle, { title: "Mission Stack" }),
      h(
        "div",
        { className: "metric-grid" },
        h(Metric, { label: "Official", value: text(release.official_version || state?.git?.latest_tag || "v2.9"), tone: "ok" }),
        h(Metric, { label: "Target", value: text(autopilot.target_version || release.target_version) }),
        h(Metric, { label: "Acceptance", value: pct(acceptance.completion_percent), tone: statusClass(acceptance.readiness) }),
        h(Metric, { label: "Stage", value: text(activeStage.id || autopilot.active_stage) }),
      ),
      h(
        "div",
        { className: "stack-list" },
        h(StackRow, { label: "Patch loop", value: autopilot.patch_loop_enabled ? "enabled" : "disabled", tone: autopilot.patch_loop_enabled ? "ok" : "pending" }),
        h(StackRow, { label: "Semantic review", value: autopilot.patch_loop_semantic_review_required ? "required" : "optional", tone: autopilot.patch_loop_semantic_review_required ? "ok" : "pending" }),
        h(StackRow, { label: "Auto repair", value: autopilot.patch_loop_auto_repair ? "enabled" : "disabled", tone: autopilot.patch_loop_auto_repair ? "ok" : "pending" }),
        h(StackRow, { label: "Controlled apply", value: autopilot.patch_loop_allow_apply ? "enabled" : "off", tone: autopilot.patch_loop_allow_apply ? "blocked" : "ok" }),
        h(StackRow, { label: "Next action", value: stage.next_action || release?.preflight?.next_action || "Inspect current evidence.", tone: "neutral" }),
      ),
    );
  }

  function ModelPanel({ state }) {
    const models = asArray(state?.config?.models);
    const providers = asArray(state?.config?.providers);
    const visibleCount = Math.min(6, Math.max(models.length, 1));
    const [modelOffset, setModelOffset] = useState(0);
    const maxOffset = Math.max(0, models.length - visibleCount);
    const visibleModels = models.slice(modelOffset, modelOffset + visibleCount);

    useEffect(() => {
      if (modelOffset > maxOffset) {
        setModelOffset(maxOffset);
      }
    }, [modelOffset, maxOffset]);

    return h(
      MovableCard,
      { id: "models", className: "panel model-panel" },
      h(SectionTitle, { title: "Models" }),
      h(
        "div",
        { className: "model-slider-row" },
        h("span", null, models.length ? `${modelOffset + 1}-${Math.min(modelOffset + visibleCount, models.length)} / ${models.length}` : "0 / 0"),
        h("input", {
          type: "range",
          className: "model-slider",
          min: 0,
          max: maxOffset,
          step: 1,
          value: Math.min(modelOffset, maxOffset),
          disabled: maxOffset === 0,
          "aria-label": "Model list position",
          onChange: (event) => setModelOffset(Number(event.target.value || 0)),
        }),
      ),
      h(
        "div",
        { className: "model-list" },
        visibleModels.length
          ? visibleModels.map((model) =>
              h(
                "div",
                { className: "model-row", key: model.alias },
                h("strong", null, model.alias),
                h("span", null, `${text(model.provider)} / ${text(model.model)}`),
              ),
            )
          : h("div", { className: "empty-state" }, "No configured models."),
      ),
      h(
        "div",
        { className: "provider-strip" },
        providers.slice(0, 4).map((provider) =>
          h(
            "div",
            { className: "provider-chip", key: provider.id },
            h("strong", null, provider.id),
            h("span", null, provider.local ? "local" : "remote"),
            h("span", null, provider.key_configured ? "key set" : "no key"),
          ),
        ),
      ),
    );
  }

  function StackRow({ label, value, tone }) {
    return h(
      "div",
      { className: "stack-row" },
      h("span", null, label),
      h("strong", { className: tone || "neutral" }, value),
    );
  }

  function SemanticGatePanel({ state, onEvidence }) {
    const gate = state?.semantic_gate || {};
    const evidence = asArray(gate.evidence_files);
    return h(
      MovableCard,
      { id: "semantic-gate", className: "panel semantic-panel" },
      h(SectionTitle, { title: "Semantic Gate" }),
      h(
        "div",
        { className: "verdict-line" },
        h("span", { className: `verdict ${statusClass(gate.apply_blocked ? "blocked" : gate.verdict === "APPROVE" ? "ok" : "pending")}` }, text(gate.verdict, "NO REVIEW")),
        h(Pill, { value: gate.apply_blocked_text || "Not evaluated", tone: gate.apply_blocked ? "blocked" : "ok", label: "Apply blocked" }),
      ),
      h(
        "dl",
        { className: "kv" },
        h("dt", null, "Loop"),
        h("dd", null, text(gate.loop_id)),
        h("dt", null, "Iteration"),
        h("dd", null, text(gate.iteration)),
        h("dt", null, "Models"),
        h("dd", null, asArray(gate.models).join(", ") || "-"),
        h("dt", null, "Reason"),
        h("dd", null, text(gate.reason)),
      ),
      h(
        "div",
        { className: "evidence-links compact" },
        evidence.length
          ? evidence.map((item) =>
              h(
                "button",
                { className: "link-button", key: `${item.label}:${item.path}`, onClick: () => onEvidence(item.path) },
                `${item.label}: ${shortPath(item.path)}`,
              ),
            )
          : h("span", { className: "muted" }, "No semantic evidence yet."),
      ),
    );
  }

  function QueuePanel({ state, onGenerate, busy }) {
    const queueState = state?.queue || {};
    const queue = queueState.queue || {};
    const items = asArray(queue.items);
    return h(
      MovableCard,
      { id: "work-orders", className: "panel" },
      h(SectionTitle, {
        title: "Work Orders",
        right: h("button", { className: "button small", onClick: onGenerate, disabled: busy }, busy ? "Writing" : "Dossier"),
      }),
      h(
        "div",
        { className: "queue-summary" },
        h(Pill, { value: queue.status || (queueState.exists ? "unknown" : "empty"), tone: statusClass(queue.status || "empty") }),
        h("span", null, `${queueState.task_count || 0} tasks`),
        h("span", null, `${queueState.blocker_count || 0} blockers`),
      ),
      h(
        "div",
        { className: "task-list" },
        items.length
          ? items.map((item) =>
              h(
                "div",
                { className: "task-row", key: item.task_id || item.work_order_id },
                h("div", { className: `status-dot ${statusClass(item.status)}` }),
                h(
                  "div",
                  null,
                  h("strong", null, `#${item.position || "?"} ${text(item.work_order_id)}`),
                  h("span", null, `${text(item.status)} | attempts ${item.attempts || 0} | retries ${item.retry_count || 0}`),
                ),
              ),
            )
          : h("div", { className: "empty-state" }, "No local queue file."),
      ),
    );
  }

  function ResearchPanel({ state }) {
    const research = state?.research || {};
    const totals = research.totals || {};
    const recent = asArray(research.recent_records);
    return h(
      MovableCard,
      { id: "research-memory", className: "panel" },
      h(SectionTitle, { title: "Research Memory" }),
      h(
        "div",
        { className: "memory-metrics" },
        h(Metric, { label: "Failures", value: totals.failures || 0, tone: totals.failures ? "pending" : "" }),
        h(Metric, { label: "Evidence", value: totals.evidence || 0 }),
        h(Metric, { label: "Decisions", value: totals.decisions || 0 }),
      ),
      h(
        "div",
        { className: "recent-list" },
        recent.length
          ? recent.slice(0, 5).map((record) =>
              h(
                "div",
                { className: "recent-row", key: `${record.project_id}:${record.kind}:${record.id}` },
                h("strong", null, record.kind),
                h("span", null, record.summary),
              ),
            )
          : h("div", { className: "empty-state" }, "No local memory records."),
      ),
    );
  }

  function NodeInspector({ node }) {
    if (!node) {
      return h(MovableCard, { id: "selected-node", className: "panel inspector" }, h(SectionTitle, { title: "Selected Node" }), h("p", { className: "muted" }, "No node selected."));
    }
    const meta = node.meta || {};
    return h(
      MovableCard,
      { id: "selected-node", className: "panel inspector" },
      h(SectionTitle, { title: "Selected Node" }),
      h("div", { className: "node-heading" }, h("strong", null, node.label), h(Pill, { value: node.status, tone: statusClass(node.status) })),
      h("p", null, text(node.detail)),
      meta.reason ? h("p", { className: "reason" }, meta.reason) : null,
      asArray(meta.blockers).length
        ? h(
            "ul",
            { className: "plain-list" },
            asArray(meta.blockers).map((item, index) => h("li", { key: index }, item)),
          )
        : null,
    );
  }

  function ActionResult({ result, onEvidence }) {
    if (!result) {
      return h(MovableCard, { id: "action-result", className: "panel result-panel" }, h(SectionTitle, { title: "Action Result" }), h("p", { className: "muted" }, "No action has run in this Web session."));
    }
    const payload = result.payload || {};
    const paths = payload.paths || {};
    return h(
      MovableCard,
      { id: "action-result", className: "panel result-panel" },
      h(SectionTitle, { title: result.label }),
      h(Pill, { value: payload.ok ? "ok" : "blocked", tone: payload.ok ? "ok" : "blocked" }),
      payload.error ? h("p", { className: "reason" }, payload.error) : null,
      payload.version ? h("p", null, `Version: ${payload.version}`) : null,
      h(
        "div",
        { className: "evidence-links compact" },
        Object.entries(paths).map(([key, value]) =>
          h("button", { className: "link-button", key, onClick: () => onEvidence(value) }, `${key}: ${shortPath(value)}`),
        ),
      ),
      payload.text ? h("pre", { className: "result-text" }, payload.text.slice(0, 3000)) : null,
    );
  }

  function EvidenceDock({ evidence, files, onOpen, onClose }) {
    return h(
      "aside",
      { className: `evidence-dock ${evidence ? "open" : ""}` },
      h(
        "div",
        { className: "dock-header" },
        h("div", null, h("h2", null, "Evidence Files"), h("span", null, `${asArray(files).length} linked files`)),
        evidence ? h("button", { className: "icon-button", onClick: onClose }, "Close") : null,
      ),
      h(
        "div",
        { className: "file-list" },
        asArray(files).slice(0, 18).map((file) =>
          h(
            "button",
            { className: "file-row", key: `${file.kind}:${file.path}`, onClick: () => onOpen(file.path) },
            h("span", null, file.label),
            h("strong", null, shortPath(file.path)),
          ),
        ),
      ),
      evidence
        ? h(
            "div",
            { className: "file-viewer" },
            h("div", { className: "viewer-path" }, evidence.path),
            evidence.loading
              ? h("div", { className: "skeleton" })
              : evidence.ok
                ? h("pre", null, evidence.content)
                : h("div", { className: "banner error" }, evidence.error || "Could not read evidence."),
          )
        : null,
    );
  }

  function EvidenceGraph({ graph, selectedId, onSelect }) {
    const viewportRef = useRef(null);
    const canvasRef = useRef(null);
    const hitRef = useRef([]);
    const dragRef = useRef(null);
    const savedGraphView = useRef(readLocalJson(GRAPH_VIEW_KEY, {})).current;
    const restoredScrollRef = useRef(false);
    const [zoom, setZoom] = useState(() => clamp(savedGraphView.zoom || 1, 0.55, 2.25));
    const [nodePositions, setNodePositions] = useState(() => savedGraphView.nodePositions || {});
    const graphKey = useMemo(() => JSON.stringify(graph || {}), [graph]);
    const nodes = asArray(graph?.nodes);
    const surface = useMemo(() => graphSurface(nodes), [graphKey]);
    const surfaceWidth = Math.round(surface.width * zoom);
    const surfaceHeight = Math.round(surface.height * zoom);

    useEffect(() => {
      setNodePositions((current) => {
        const valid = new Set(nodes.map((node) => node.id));
        const next = {};
        Object.entries(current).forEach(([key, value]) => {
          if (valid.has(key)) next[key] = value;
        });
        return next;
      });
    }, [graphKey]);

    useEffect(() => {
      const viewport = viewportRef.current;
      writeLocalJson(GRAPH_VIEW_KEY, {
        zoom,
        nodePositions,
        scrollLeft: viewport ? viewport.scrollLeft : Number(savedGraphView.scrollLeft || 0),
        scrollTop: viewport ? viewport.scrollTop : Number(savedGraphView.scrollTop || 0),
      });
    }, [zoom, JSON.stringify(nodePositions)]);

    useEffect(() => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      let frame = 0;

      function resizeAndDraw() {
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(() => {
          const rect = canvas.getBoundingClientRect();
          const ratio = window.devicePixelRatio || 1;
          canvas.width = Math.max(1, Math.floor(rect.width * ratio));
          canvas.height = Math.max(1, Math.floor(rect.height * ratio));
          ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
          drawGraph(ctx, graph || { nodes: [], edges: [] }, surface, zoom, nodePositions, selectedId, hitRef);
        });
      }

      const observer = new ResizeObserver(resizeAndDraw);
      observer.observe(canvas);
      resizeAndDraw();
      requestAnimationFrame(() => {
        const viewport = viewportRef.current;
        if (!viewport || restoredScrollRef.current) return;
        viewport.scrollLeft = Number(savedGraphView.scrollLeft || 0);
        viewport.scrollTop = Number(savedGraphView.scrollTop || 0);
        restoredScrollRef.current = true;
      });
      return () => {
        cancelAnimationFrame(frame);
        observer.disconnect();
      };
    }, [graphKey, selectedId, zoom, JSON.stringify(nodePositions), surface.width, surface.height]);

    function canvasPoint(event) {
      const rect = canvasRef.current.getBoundingClientRect();
      return {
        x: event.clientX - rect.left,
        y: event.clientY - rect.top,
        baseX: (event.clientX - rect.left) / zoom,
        baseY: (event.clientY - rect.top) / zoom,
      };
    }

    function nodeAt(event) {
      const point = canvasPoint(event);
      return hitRef.current.find((box) => point.x >= box.x && point.x <= box.x + box.w && point.y >= box.y && point.y <= box.y + box.h);
    }

    function handleClick(event) {
      const hit = nodeAt(event);
      if (!hit) return;
      const node = asArray(graph.nodes).find((item) => item.id === hit.id);
      if (node) onSelect(node);
    }

    function handlePointerDown(event) {
      const hit = nodeAt(event);
      if (!hit || event.button !== 0) return;
      const point = canvasPoint(event);
      dragRef.current = {
        id: hit.id,
        offsetX: point.baseX - hit.baseX,
        offsetY: point.baseY - hit.baseY,
      };
      canvasRef.current.setPointerCapture(event.pointerId);
      canvasRef.current.style.cursor = "grabbing";
      event.preventDefault();
    }

    function handleMove(event) {
      const drag = dragRef.current;
      if (drag) {
        const point = canvasPoint(event);
        setNodePositions((current) => {
          const nextX = clamp(point.baseX - drag.offsetX, 16, surface.width - 170);
          const nextY = clamp(point.baseY - drag.offsetY, 16, surface.height - 80);
          return { ...current, [drag.id]: { x: nextX, y: nextY } };
        });
        event.preventDefault();
        return;
      }
      const hit = nodeAt(event);
      canvasRef.current.style.cursor = hit ? "pointer" : "default";
    }

    function handlePointerUp(event) {
      if (!dragRef.current) return;
      dragRef.current = null;
      try {
        canvasRef.current.releasePointerCapture(event.pointerId);
      } catch (_err) {
        // Pointer capture may already be released by the browser.
      }
      canvasRef.current.style.cursor = "pointer";
    }

    function changeZoom(nextZoom) {
      setZoom(clamp(nextZoom, 0.55, 2.25));
    }

    function saveScroll() {
      const viewport = viewportRef.current;
      if (!viewport) return;
      writeLocalJson(GRAPH_VIEW_KEY, {
        zoom,
        nodePositions,
        scrollLeft: viewport.scrollLeft,
        scrollTop: viewport.scrollTop,
      });
    }

    function fitGraph() {
      const viewport = viewportRef.current;
      if (!viewport) return;
      const next = clamp(Math.min((viewport.clientWidth - 24) / surface.width, (viewport.clientHeight - 24) / surface.height), 0.55, 1.4);
      setZoom(next);
      requestAnimationFrame(() => {
        viewport.scrollLeft = 0;
        viewport.scrollTop = 0;
        saveScroll();
      });
    }

    function focusSelected() {
      const viewport = viewportRef.current;
      if (!viewport || !selectedId) return;
      const layout = layoutNodes(nodes, surface.width, surface.height, nodePositions);
      const box = layout.get(selectedId);
      if (!box) return;
      viewport.scrollLeft = Math.max(0, (box.x + box.w / 2) * zoom - viewport.clientWidth / 2);
      viewport.scrollTop = Math.max(0, (box.y + box.h / 2) * zoom - viewport.clientHeight / 2);
      saveScroll();
    }

    return h(
      "div",
      { className: "graph-workbench" },
      h(
        "div",
        { className: "graph-tools" },
        h("button", { className: "button small", onClick: () => changeZoom(zoom - 0.15) }, "Zoom out"),
        h("span", { className: "zoom-readout" }, `${Math.round(zoom * 100)}%`),
        h("button", { className: "button small", onClick: () => changeZoom(zoom + 0.15) }, "Zoom in"),
        h("button", { className: "button small", onClick: fitGraph }, "Fit"),
        h("button", { className: "button small", onClick: focusSelected, disabled: !selectedId }, "Focus"),
        h("button", { className: "button small", onClick: () => setNodePositions({}) }, "Reset"),
      ),
      h(
        "div",
        { ref: viewportRef, className: "graph-viewport", onScroll: saveScroll },
        h("canvas", {
          ref: canvasRef,
          className: "evidence-canvas",
          style: { width: `${surfaceWidth}px`, height: `${surfaceHeight}px` },
          onClick: handleClick,
          onPointerDown: handlePointerDown,
          onPointerMove: handleMove,
          onPointerUp: handlePointerUp,
          onPointerCancel: handlePointerUp,
        }),
      ),
    );
  }

  function graphSurface(nodes) {
    const lanes = new Map();
    const laneOrder = ["core", "queue", "task", "semantic", "memory", "release"];
    nodes.forEach((node) => {
      const type = laneOrder.includes(node.type) ? node.type : "core";
      lanes.set(type, (lanes.get(type) || 0) + 1);
    });
    const tallestLane = Math.max(1, ...Array.from(lanes.values()));
    return {
      width: Math.max(1180, laneOrder.length * 230, nodes.length * 112),
      height: Math.max(430, tallestLane * 96 + 120),
    };
  }

  function drawGraph(ctx, graph, surface, zoom, nodePositions, selectedId, hitRef) {
    const nodes = asArray(graph.nodes);
    const edges = asArray(graph.edges);
    const width = surface.width * zoom;
    const height = surface.height * zoom;
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = "#111417";
    ctx.fillRect(0, 0, width, height);
    drawGrid(ctx, width, height);
    if (!nodes.length) {
      ctx.fillStyle = "#94a3ad";
      ctx.font = "14px Inter, Segoe UI, sans-serif";
      ctx.fillText("No graph data.", 24, 36);
      hitRef.current = [];
      return;
    }
    const baseLayout = layoutNodes(nodes, surface.width, surface.height, nodePositions);
    const layout = scaledLayout(baseLayout, zoom);
    edges.forEach((edge) => drawEdge(ctx, layout.get(edge.source), layout.get(edge.target), edge.label));
    const hits = [];
    nodes.forEach((node) => {
      const box = layout.get(node.id);
      const baseBox = baseLayout.get(node.id);
      if (!box) return;
      drawNode(ctx, node, box, node.id === selectedId);
      hits.push({ id: node.id, x: box.x, y: box.y, w: box.w, h: box.h, baseX: baseBox.x, baseY: baseBox.y });
    });
    hitRef.current = hits;
  }

  function layoutNodes(nodes, width, height, nodePositions = {}) {
    const laneOrder = ["core", "queue", "task", "semantic", "memory", "release"];
    const lanes = new Map();
    nodes.forEach((node) => {
      const type = laneOrder.includes(node.type) ? node.type : "core";
      if (!lanes.has(type)) lanes.set(type, []);
      lanes.get(type).push(node);
    });
    const map = new Map();
    const marginX = Math.max(20, width * 0.025);
    const laneGap = width <= 760 ? 120 : (width - marginX * 2) / Math.max(1, laneOrder.length - 1);
    const boxW = Math.max(118, Math.min(168, width / 6.4));
    const boxH = 68;
    laneOrder.forEach((lane, laneIndex) => {
      const items = lanes.get(lane) || [];
      const x = marginX + laneIndex * laneGap - boxW / 2;
      const total = items.length * boxH + Math.max(0, items.length - 1) * 18;
      let y = Math.max(22, (height - total) / 2);
      items.forEach((node) => {
        const custom = nodePositions[node.id];
        map.set(node.id, {
          x: custom ? clamp(custom.x, 14, width - boxW - 14) : Math.max(14, Math.min(width - boxW - 14, x)),
          y: custom ? clamp(custom.y, 14, height - boxH - 14) : y,
          w: boxW,
          h: boxH,
        });
        y += boxH + 18;
      });
    });
    return map;
  }

  function scaledLayout(baseLayout, zoom) {
    const scaled = new Map();
    baseLayout.forEach((box, key) => {
      scaled.set(key, {
        x: box.x * zoom,
        y: box.y * zoom,
        w: box.w * zoom,
        h: box.h * zoom,
      });
    });
    return scaled;
  }

  function drawGrid(ctx, width, height) {
    ctx.strokeStyle = "rgba(255,255,255,0.035)";
    ctx.lineWidth = 1;
    for (let x = 0; x < width; x += 32) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
      ctx.stroke();
    }
    for (let y = 0; y < height; y += 32) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
    }
  }

  function drawEdge(ctx, source, target, label) {
    if (!source || !target) return;
    const sx = source.x + source.w;
    const sy = source.y + source.h / 2;
    const tx = target.x;
    const ty = target.y + target.h / 2;
    const mid = Math.max(28, (tx - sx) / 2);
    ctx.strokeStyle = "rgba(126, 149, 162, 0.62)";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(sx, sy);
    ctx.bezierCurveTo(sx + mid, sy, tx - mid, ty, tx, ty);
    ctx.stroke();
    drawArrow(ctx, tx, ty);
    if (label && Math.abs(tx - sx) > 90) {
      ctx.fillStyle = "#7e959f";
      ctx.font = "11px Inter, Segoe UI, sans-serif";
      ctx.fillText(label, sx + mid - 18, (sy + ty) / 2 - 6);
    }
  }

  function drawArrow(ctx, x, y) {
    ctx.fillStyle = "rgba(126, 149, 162, 0.85)";
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x - 8, y - 4);
    ctx.lineTo(x - 8, y + 4);
    ctx.closePath();
    ctx.fill();
  }

  function drawNode(ctx, node, box, selected) {
    const tone = colorForStatus(node.status);
    roundRect(ctx, box.x, box.y, box.w, box.h, 8);
    ctx.fillStyle = selected ? "#202a2c" : "#171c1f";
    ctx.fill();
    ctx.strokeStyle = selected ? tone.accent : "#2c3438";
    ctx.lineWidth = selected ? 2 : 1;
    ctx.stroke();
    ctx.fillStyle = tone.accent;
    roundRect(ctx, box.x + 10, box.y + 10, 8, box.h - 20, 4);
    ctx.fill();
    ctx.fillStyle = "#e8edf0";
    ctx.font = "600 13px Inter, Segoe UI, sans-serif";
    drawClippedText(ctx, node.label, box.x + 26, box.y + 24, box.w - 36);
    ctx.fillStyle = "#9aa8af";
    ctx.font = "12px Inter, Segoe UI, sans-serif";
    drawClippedText(ctx, node.detail || node.type, box.x + 26, box.y + 44, box.w - 36);
    ctx.fillStyle = tone.bg;
    roundRect(ctx, box.x + 26, box.y + box.h - 19, Math.min(box.w - 36, 74), 14, 7);
    ctx.fill();
    ctx.fillStyle = tone.fg;
    ctx.font = "10px Inter, Segoe UI, sans-serif";
    drawClippedText(ctx, String(node.status || "neutral").toUpperCase(), box.x + 34, box.y + box.h - 8, Math.min(box.w - 48, 62));
  }

  function roundRect(ctx, x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  }

  function drawClippedText(ctx, value, x, y, maxWidth) {
    const clean = String(value || "");
    if (ctx.measureText(clean).width <= maxWidth) {
      ctx.fillText(clean, x, y);
      return;
    }
    let out = clean;
    while (out.length > 1 && ctx.measureText(`${out}...`).width > maxWidth) {
      out = out.slice(0, -1);
    }
    ctx.fillText(`${out}...`, x, y);
  }

  function colorForStatus(status) {
    const tone = statusClass(status);
    if (tone === "ok") return { accent: "#42d392", bg: "rgba(66,211,146,0.16)", fg: "#95f0c7" };
    if (tone === "blocked") return { accent: "#ff6b6b", bg: "rgba(255,107,107,0.16)", fg: "#ffb0b0" };
    if (tone === "running") return { accent: "#36c5b6", bg: "rgba(54,197,182,0.16)", fg: "#91eee5" };
    if (tone === "queued") return { accent: "#8fb7ff", bg: "rgba(143,183,255,0.16)", fg: "#c7dbff" };
    if (tone === "pending") return { accent: "#f2b84b", bg: "rgba(242,184,75,0.16)", fg: "#ffd98d" };
    if (tone === "skipped") return { accent: "#b9a7ff", bg: "rgba(185,167,255,0.16)", fg: "#d7ccff" };
    return { accent: "#a8b3ba", bg: "rgba(168,179,186,0.14)", fg: "#d7dde0" };
  }

  function shortPath(path) {
    const clean = String(path || "");
    if (clean.length <= 48) return clean;
    return `...${clean.slice(-45)}`;
  }

  const root = ReactDOM.createRoot(document.getElementById("root"));
  root.render(h(App));
})();
