/* Perfect Saturday Planner — Vanilla JS SSE Streaming Client */

(() => {
  const PRESETS = {
    assignment: {
      mode: "guided",
      payload: {
        city: "Bangalore",
        budget: 2000,
        available_time: "4 hours",
        mood: "tired but wants to do something fun",
        interests: ["food", "music", "walks"],
        constraints: ["vegetarian", "avoid crowded places"],
      },
    },
    freetext_mumbai: {
      mode: "freetext",
      payload: {
        raw_text:
          "I'm in Mumbai with 1500 rupees and 3 hours, want coffee and art, no crowds",
      },
    },
    vague: {
      mode: "freetext",
      payload: {
        raw_text: "Plan something chill for me this Saturday",
      },
    },
    impossible: {
      mode: "json",
      payload: {
        city: "Bangalore",
        budget: 150,
        available_time: "6 hours",
        mood: "tired",
        interests: ["food", "music"],
        constraints: ["vegetarian"],
      },
    },
  };

  let activeTab = "guided";
  let currentController = null;
  let lastSubmittedPayload = null;
  const traceRows = new Map();

  // DOM References
  const tabButtons = Array.from(document.querySelectorAll("[data-tab]"));
  const panels = {
    guided: document.getElementById("panel-guided"),
    freetext: document.getElementById("panel-freetext"),
    json: document.getElementById("panel-json"),
  };

  const form = document.getElementById("planner-form");
  const inputCity = document.getElementById("input-city");
  const inputBudget = document.getElementById("input-budget");
  const inputTime = document.getElementById("input-time");
  const inputStartTime = document.getElementById("input-start-time");
  const inputMood = document.getElementById("input-mood");
  const inputRawText = document.getElementById("input-raw-text");
  const inputJson = document.getElementById("input-json");
  const jsonError = document.getElementById("json-error");
  const btnFormatJson = document.getElementById("btn-format-json");
  const btnSubmit = document.getElementById("btn-submit");
  const btnSubmitLabel = document.getElementById("btn-submit-label");
  const btnCancel = document.getElementById("btn-cancel");

  const traceSection = document.getElementById("trace-section");
  const tracePulse = document.getElementById("trace-pulse");
  const traceCounter = document.getElementById("trace-step-counter");
  const traceList = document.getElementById("trace-list");

  const emptyState = document.getElementById("empty-state");
  const errorCard = document.getElementById("error-card");
  const errorMessage = document.getElementById("error-message");
  const clarifyCard = document.getElementById("clarify-card");
  const clarifyForm = document.getElementById("clarify-form");
  const clarifyQuestions = document.getElementById("clarify-questions");
  const planView = document.getElementById("plan-view");

  const planStatusPill = document.getElementById("plan-status-pill");
  const planWeatherBadge = document.getElementById("plan-weather-badge");
  const planSummary = document.getElementById("plan-summary");
  const planFallbackBanner = document.getElementById("plan-fallback-banner");
  const planFallbackReason = document.getElementById("plan-fallback-reason");

  const budgetTotalBadge = document.getElementById("budget-total-badge");
  const budgetBar = document.getElementById("budget-bar");
  const budgetLegend = document.getElementById("budget-legend");
  const stopsTimeline = document.getElementById("stops-timeline");
  const tradeoffsList = document.getElementById("tradeoffs-list");
  const validationList = document.getElementById("validation-list");

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function refreshIcons() {
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons();
    }
  }

  function getChipValues(containerId) {
    const container = document.getElementById(containerId);
    return Array.from(container.querySelectorAll(".chip.active")).map(
      (btn) => btn.dataset.value
    );
  }

  function setChipValues(containerId, values) {
    const set = new Set((values || []).map((v) => v.toLowerCase()));
    const container = document.getElementById(containerId);
    container.querySelectorAll(".chip").forEach((btn) => {
      btn.classList.toggle("active", set.has(btn.dataset.value.toLowerCase()));
    });
  }

  function buildGuidedPayload() {
    const payload = {};
    if (inputCity.value.trim()) payload.city = inputCity.value.trim();
    if (inputBudget.value !== "") payload.budget = Number(inputBudget.value);
    if (inputTime.value.trim()) payload.available_time = inputTime.value.trim();
    if (inputStartTime && inputStartTime.value) payload.start_time = inputStartTime.value;
    if (inputMood.value.trim()) payload.mood = inputMood.value.trim();
    payload.interests = getChipValues("interests-chips");
    payload.constraints = getChipValues("constraints-chips");
    return payload;
  }

  function syncGuidedToJson() {
    inputJson.value = JSON.stringify(buildGuidedPayload(), null, 2);
    jsonError.classList.add("hidden");
  }

  function populateGuidedFromPayload(p) {
    if (p.city !== undefined) inputCity.value = p.city || "";
    if (p.budget !== undefined) inputBudget.value = p.budget;
    if (p.available_time !== undefined) inputTime.value = p.available_time || "";
    if (inputStartTime) inputStartTime.value = p.start_time || "";
    if (p.mood !== undefined) inputMood.value = p.mood || "";
    if (Array.isArray(p.interests)) setChipValues("interests-chips", p.interests);
    if (Array.isArray(p.constraints)) setChipValues("constraints-chips", p.constraints);
  }

  function switchTab(nextTab) {
    activeTab = nextTab;
    tabButtons.forEach((btn) => {
      const isSelected = btn.dataset.tab === nextTab;
      btn.classList.toggle("active", isSelected);
      btn.setAttribute("aria-selected", String(isSelected));
    });
    Object.entries(panels).forEach(([name, panel]) => {
      panel.classList.toggle("hidden", name !== nextTab);
    });
    if (nextTab === "json" && !inputJson.value.trim()) {
      syncGuidedToJson();
    }
  }

  function getActivePayload() {
    jsonError.classList.add("hidden");
    if (activeTab === "guided") {
      return buildGuidedPayload();
    }
    if (activeTab === "freetext") {
      return { raw_text: inputRawText.value.trim() };
    }
    try {
      const parsed = JSON.parse(inputJson.value);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("Payload must be a JSON object.");
      }
      return parsed;
    } catch (err) {
      jsonError.textContent = `Invalid JSON: ${err.message}`;
      jsonError.classList.remove("hidden");
      return null;
    }
  }

  function setLoading(isLoading) {
    btnSubmit.disabled = isLoading;
    btnSubmitLabel.textContent = isLoading ? "Planning..." : "Plan My Saturday";
    btnCancel.classList.toggle("hidden", !isLoading);
    tracePulse.classList.toggle("animate-pulse", isLoading);
    tracePulse.classList.toggle("bg-amber-500", isLoading);
    tracePulse.classList.toggle("bg-emerald-500", !isLoading);
  }

  function resetViewsForNewRun() {
    emptyState.classList.add("hidden");
    errorCard.classList.add("hidden");
    clarifyCard.classList.add("hidden");
    planView.classList.add("hidden");
    traceSection.classList.remove("hidden");
    traceList.innerHTML = "";
    traceRows.clear();
    traceCounter.textContent = "0 steps";
  }

  function updateTraceCount() {
    const completed = Array.from(traceRows.values()).filter(
      (r) => r.dataset.status !== "running"
    ).length;
    traceCounter.textContent = `${completed}/${traceRows.size} steps`;
  }

  function renderTraceEvent(ev) {
    const key = `${ev.step ?? "x"}-${ev.tool ?? "step"}`;
    let row = traceRows.get(key);
    if (!row) {
      row = el("li", "py-2.5 flex items-start justify-between gap-3 fade-in");
      traceRows.set(key, row);
      traceList.appendChild(row);
    }

    row.dataset.status = ev.status || "done";
    row.innerHTML = "";

    const left = el("div", "flex items-start gap-2.5 min-w-0");
    let badge;
    if (ev.status === "running") {
      badge = el(
        "span",
        "mt-0.5 w-4 h-4 rounded-full border-2 border-amber-500 border-t-transparent animate-spin shrink-0"
      );
    } else if (ev.status === "warning") {
      badge = el(
        "span",
        "mt-0.5 w-4 h-4 rounded-full bg-amber-100 text-amber-800 flex items-center justify-center font-bold text-[10px] shrink-0",
        "!"
      );
    } else if (ev.status === "error") {
      badge = el(
        "span",
        "mt-0.5 w-4 h-4 rounded-full bg-rose-100 text-rose-700 flex items-center justify-center font-bold text-[10px] shrink-0",
        "×"
      );
    } else {
      badge = el(
        "span",
        "mt-0.5 w-4 h-4 rounded-full bg-emerald-100 text-emerald-700 flex items-center justify-center font-bold text-[10px] shrink-0",
        "✓"
      );
    }

    const body = el("div", "min-w-0");
    const title = el("div", "font-mono font-medium text-stone-800 truncate", ev.tool || "agent");
    body.appendChild(title);

    if (ev.summary) {
      body.appendChild(el("p", "text-stone-600 mt-0.5 leading-snug", ev.summary));
    }
    if (ev.message) {
      const msgClass =
        ev.status === "warning"
          ? "text-amber-800 bg-amber-50/90 px-2 py-1 rounded mt-1 leading-snug"
          : "text-stone-500 mt-0.5 leading-snug";
      body.appendChild(el("p", msgClass, ev.message));
    }

    left.appendChild(badge);
    left.appendChild(body);
    row.appendChild(left);

    if (typeof ev.duration_ms === "number") {
      row.appendChild(
        el(
          "span",
          "font-mono text-[11px] text-stone-400 shrink-0",
          `${ev.duration_ms}ms`
        )
      );
    }
    updateTraceCount();
  }

  function renderClarify(ev) {
    clarifyQuestions.innerHTML = "";
    (ev.questions || []).forEach((q, idx) => {
      const wrap = el("div", "space-y-1");
      const inputId = `clarify-q-${idx}`;
      const label = el("label", "block text-xs font-semibold text-stone-800", q);
      label.setAttribute("for", inputId);

      const input = el("input", "field-input");
      input.id = inputId;
      input.type = "text";
      input.required = true;
      input.dataset.question = q;
      input.placeholder = "Type your answer...";

      wrap.appendChild(label);
      wrap.appendChild(input);
      clarifyQuestions.appendChild(wrap);
    });
    clarifyCard.classList.remove("hidden");
    const firstInput = clarifyQuestions.querySelector("input");
    if (firstInput) firstInput.focus();
  }

  function renderBudget(cost) {
    const budgetCard = document.getElementById("budget-card");
    if (!cost) {
      budgetCard.classList.add("hidden");
      return;
    }
    budgetCard.classList.remove("hidden");

    const limit = Math.max(cost.budget_limit || cost.total || 1, 1);
    const foodPct = Math.min(100, (cost.food / limit) * 100);
    const actPct = Math.min(100 - foodPct, (cost.activities / limit) * 100);
    const transitPct = Math.min(100 - foodPct - actPct, (cost.local_transit / limit) * 100);

    budgetTotalBadge.textContent = `₹${Math.round(cost.total)} / ₹${Math.round(cost.budget_limit)} ${
      cost.within_budget ? "• Within Budget" : `• Over by ₹${Math.round(cost.overage)}`
    }`;
    budgetTotalBadge.className = `text-xs font-semibold font-mono ${
      cost.within_budget ? "text-emerald-700" : "text-rose-700"
    }`;

    budgetBar.innerHTML = "";
    const segments = [
      { pct: foodPct, color: "bg-amber-500", label: `Food: ₹${Math.round(cost.food)}` },
      { pct: actPct, color: "bg-emerald-600", label: `Activities: ₹${Math.round(cost.activities)}` },
      { pct: transitPct, color: "bg-sky-500", label: `Transit (${cost.transit_hops} hop${cost.transit_hops === 1 ? "" : "s"}): ₹${Math.round(cost.local_transit)}` },
    ];
    segments.forEach((seg) => {
      if (seg.pct > 0) {
        const barSeg = el("div", `${seg.color} h-full transition-all`);
        barSeg.style.width = `${seg.pct.toFixed(1)}%`;
        barSeg.title = seg.label;
        budgetBar.appendChild(barSeg);
      }
    });

    budgetLegend.innerHTML = "";
    segments.forEach((seg) => {
      const item = el("span", "inline-flex items-center gap-1.5");
      item.appendChild(el("span", `w-2.5 h-2.5 rounded-full ${seg.color}`));
      item.appendChild(el("span", "", seg.label));
      budgetLegend.appendChild(item);
    });
  }

  function renderFinalPlan(plan) {
    if (!plan) return;
    clarifyCard.classList.add("hidden");
    planView.classList.remove("hidden");

    const isFallback = plan.status === "fallback";
    planStatusPill.className = isFallback
      ? "inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold bg-amber-100 text-amber-900"
      : "inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-900";
    planStatusPill.textContent = isFallback ? "Fallback Plan (Safe Mode)" : "Verified Plan";

    if (plan.weather_context) {
      planWeatherBadge.textContent = plan.weather_context;
      planWeatherBadge.classList.remove("hidden");
    } else {
      planWeatherBadge.classList.add("hidden");
    }

    planSummary.textContent = plan.summary || "";

    if (plan.fallback_reason) {
      planFallbackReason.textContent = plan.fallback_reason;
      planFallbackBanner.classList.remove("hidden");
    } else {
      planFallbackBanner.classList.add("hidden");
    }

    renderBudget(plan.cost_breakdown);

    stopsTimeline.innerHTML = "";
    (plan.stops || []).forEach((stop) => {
      const li = el("li", "relative pl-6 pb-1");
      const dot = el(
        "span",
        "absolute -left-[13px] top-0.5 w-6 h-6 rounded-full bg-stone-900 text-white text-xs font-bold flex items-center justify-center ring-4 ring-white",
        stop.order
      );
      li.appendChild(dot);

      const card = el("div", "rounded-xl border border-stone-200/90 bg-stone-50/40 p-4 space-y-2.5");

      // Meta row
      const topRow = el("div", "flex flex-wrap items-center justify-between gap-2");
      const timeBadge = el("span", "font-mono text-xs font-semibold text-amber-800 bg-amber-100/80 px-2.5 py-0.5 rounded-md", stop.time_slot);
      const rightMeta = el("div", "flex flex-wrap items-center gap-1.5 text-xs");
      rightMeta.appendChild(
        el("span", "px-2 py-0.5 rounded bg-stone-200/70 text-stone-700 font-medium capitalize", stop.category)
      );
      rightMeta.appendChild(
        el(
          "span",
          stop.source === "osm_live"
            ? "px-2 py-0.5 rounded bg-emerald-100 text-emerald-800 font-medium"
            : "px-2 py-0.5 rounded bg-stone-200/80 text-stone-700 font-medium",
          stop.source === "osm_live" ? "Live OSM" : "Curated"
        )
      );
      rightMeta.appendChild(
        el("span", "font-mono font-semibold text-stone-900 ml-1", `₹${Math.round(stop.estimated_cost)}`)
      );
      topRow.appendChild(timeBadge);
      topRow.appendChild(rightMeta);
      card.appendChild(topRow);

      // Title + neighborhood
      const heading = el("div", "");
      heading.appendChild(el("h4", "text-base font-semibold text-stone-900", stop.title));
      heading.appendChild(
        el(
          "p",
          "text-xs text-stone-500 mt-0.5",
          `${stop.neighborhood} • ${stop.duration_minutes} mins`
        )
      );
      card.appendChild(heading);

      // Why this fits you
      if (stop.why_it_fits) {
        const fitBox = el("div", "rounded-lg bg-white border border-stone-200/80 p-3 text-xs text-stone-700 leading-relaxed");
        fitBox.appendChild(el("span", "font-semibold text-stone-900 block mb-0.5", "Why this fits you"));
        fitBox.appendChild(el("span", "", stop.why_it_fits));
        card.appendChild(fitBox);
      }

      // Trade-off note
      if (stop.trade_off_note) {
        const tradeRow = el("p", "text-xs text-stone-600 flex items-start gap-1.5");
        tradeRow.appendChild(el("span", "font-semibold text-stone-700 shrink-0", "Trade-off:"));
        tradeRow.appendChild(el("span", "", stop.trade_off_note));
        card.appendChild(tradeRow);
      }

      li.appendChild(card);
      stopsTimeline.appendChild(li);
    });

    tradeoffsList.innerHTML = "";
    (plan.trade_offs || []).forEach((item) => {
      const li = el("li", "flex items-start gap-2");
      li.appendChild(el("span", "text-amber-600 font-bold", "•"));
      li.appendChild(el("span", "", item));
      tradeoffsList.appendChild(li);
    });

    validationList.innerHTML = "";
    (plan.validation_notes || []).forEach((item) => {
      const li = el("li", "flex items-start gap-2");
      li.appendChild(el("span", "text-emerald-600 font-bold", "✓"));
      li.appendChild(el("span", "", item));
      validationList.appendChild(li);
    });

    refreshIcons();
  }

  function showError(msg) {
    errorMessage.textContent = msg;
    errorCard.classList.remove("hidden");
  }

  async function streamPlan(payload) {
    if (currentController) {
      currentController.abort();
    }
    currentController = new AbortController();
    lastSubmittedPayload = payload;
    resetViewsForNewRun();
    setLoading(true);

    try {
      const response = await fetch("/api/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: currentController.signal,
      });

      if (!response.ok || !response.body) {
        throw new Error(`Server returned HTTP ${response.status}`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";

        for (const frame of frames) {
          const line = frame.trim();
          if (!line.startsWith("data: ")) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === "trace") {
            renderTraceEvent(ev);
          } else if (ev.type === "clarify") {
            renderClarify(ev);
          } else if (ev.type === "final") {
            renderFinalPlan(ev.plan);
          } else if (ev.type === "error") {
            showError(ev.message || "Unexpected error while planning.");
          }
        }
      }
    } catch (err) {
      if (err.name !== "AbortError") {
        showError(err.message || "Failed to connect to planner stream.");
      }
    } finally {
      setLoading(false);
      currentController = null;
      refreshIcons();
    }
  }

  // Tab Listeners + Keyboard Navigation
  tabButtons.forEach((btn, idx) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const dir = e.key === "ArrowRight" ? 1 : -1;
        const nextBtn = tabButtons[(idx + dir + tabButtons.length) % tabButtons.length];
        nextBtn.focus();
        switchTab(nextBtn.dataset.tab);
      }
    });
  });

  // Chip Toggles
  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      chip.classList.toggle("active");
    });
  });

  // Format JSON button
  btnFormatJson.addEventListener("click", () => {
    jsonError.classList.add("hidden");
    try {
      const parsed = JSON.parse(inputJson.value);
      inputJson.value = JSON.stringify(parsed, null, 2);
    } catch (err) {
      jsonError.textContent = `Invalid JSON: ${err.message}`;
      jsonError.classList.remove("hidden");
    }
  });

  // Quick Presets (populate inputs only; planning starts when user clicks "Plan My Saturday")
  const presetButtons = Array.from(document.querySelectorAll("[data-preset]"));
  presetButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const preset = PRESETS[btn.dataset.preset];
      if (!preset) return;
      presetButtons.forEach((b) => b.classList.remove("ring-2", "ring-amber-500"));
      btn.classList.add("ring-2", "ring-amber-500");
      switchTab(preset.mode);
      if (preset.mode === "guided") {
        populateGuidedFromPayload(preset.payload);
        syncGuidedToJson();
      } else if (preset.mode === "freetext") {
        inputRawText.value = preset.payload.raw_text || "";
      } else if (preset.mode === "json") {
        inputJson.value = JSON.stringify(preset.payload, null, 2);
      }
      jsonError.classList.add("hidden");
    });
  });

  // Prevent implicit form submission (e.g. pressing Enter in an input); only run on button click
  form.addEventListener("submit", (e) => {
    e.preventDefault();
  });

  btnSubmit.addEventListener("click", () => {
    const payload = getActivePayload();
    if (payload) {
      streamPlan(payload);
    }
  });

  // Cancel Stream
  btnCancel.addEventListener("click", () => {
    if (currentController) {
      currentController.abort();
    }
  });

  // Clarification Resubmit
  clarifyForm.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!lastSubmittedPayload) return;
    const clarifications = { ...(lastSubmittedPayload.clarifications || {}) };
    clarifyQuestions.querySelectorAll("input[data-question]").forEach((input) => {
      clarifications[input.dataset.question] = input.value.trim();
    });
    streamPlan({ ...lastSubmittedPayload, clarifications });
  });

  // Initial state
  syncGuidedToJson();
  refreshIcons();
})();
