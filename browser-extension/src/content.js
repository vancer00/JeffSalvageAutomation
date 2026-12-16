/**
 * JeffAutomation Content Script — Point-and-Click Wizard Mapper, Page Auto-Detector,
 * and Framework-Safe Sequential Conditional Filler (Issues #15 & #16).
 *
 * HARD SAFETY INVARIANT:
 * This script NEVER clicks submit buttons, Next buttons, or navigation links.
 * Jeff always reviews every populated screen and submits himself.
 */

(function () {
  "use strict";

  // Idempotent guard so on-demand chrome.scripting.executeScript never duplicates listeners
  if (window.__JEFF_AUTOMATION_LOADED__) {
    return;
  }
  window.__JEFF_AUTOMATION_LOADED__ = true;

  const CONDITIONAL_PARENT_FIELDS = new Set([
    "ownership_type",
    "has_dln",
    "has_public_vin_plate",
    "requires_parts_labeling"
  ]);

  const FORBIDDEN_BUTTON_TEXT_RE = /\b(submit|next|continue|save|finish|confirm|proceed)\b/i;

  let currentMappings = { origin: "", pages: {} };
  let lastDetectedPageId = "";
  let pickState = null; // { mode: "field" | "anchor", field?: string, pageId?: string }
  let highlightEl = null;
  let bannerEl = null;

  function persistMappingsLocal(mappings) {
    if (typeof chrome !== "undefined" && chrome.storage?.local && mappings) {
      try {
        chrome.storage.local.set({ jeff_portal_mappings: mappings }).catch(() => {});
      } catch {
        // Ignore outside extension context
      }
    }
  }

  if (typeof chrome !== "undefined" && chrome.storage?.local) {
    try {
      chrome.storage.local.get(["jeff_portal_mappings"], (res) => {
        if (res && res.jeff_portal_mappings && res.jeff_portal_mappings.pages) {
          currentMappings = res.jeff_portal_mappings;
          notifyDetectedPageIfChanged();
        }
      });
    } catch {
      // Ignore outside extension context
    }
  }

  function isForbiddenSubmitOrNavElement(el) {
    if (!el || !el.tagName) return false;
    const tag = el.tagName.toUpperCase();
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (tag === "BUTTON" || (tag === "INPUT" && (type === "submit" || type === "button" || type === "image"))) {
      return true;
    }
    if (tag === "A") {
      const txt = (el.textContent || "").trim();
      if (FORBIDDEN_BUTTON_TEXT_RE.test(txt)) return true;
    }
    return false;
  }

  function findLabelTextForElement(el) {
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.textContent) return lbl.textContent.trim();
    }
    const parentLabel = el.closest("label");
    if (parentLabel && parentLabel.textContent) return parentLabel.textContent.trim();
    const prev = el.previousElementSibling;
    if (prev && prev.tagName === "LABEL" && prev.textContent) return prev.textContent.trim();
    return "";
  }

  function buildCssFallbackPath(el) {
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === Node.ELEMENT_NODE && parts.length < 5) {
      let sel = cur.tagName.toLowerCase();
      if (cur.id) {
        parts.unshift(`#${CSS.escape(cur.id)}`);
        break;
      }
      const siblings = cur.parentElement
        ? Array.from(cur.parentElement.children).filter((c) => c.tagName === cur.tagName)
        : [];
      if (siblings.length > 1) {
        const idx = siblings.indexOf(cur) + 1;
        sel += `:nth-of-type(${idx})`;
      }
      parts.unshift(sel);
      cur = cur.parentElement;
    }
    return parts.join(" > ");
  }

  function buildSelectorRecipe(el, field) {
    return {
      field,
      id: el.id || "",
      name: el.getAttribute("name") || "",
      ariaLabel: el.getAttribute("aria-label") || "",
      labelText: findLabelTextForElement(el),
      cssPath: buildCssFallbackPath(el),
      tagName: el.tagName.toUpperCase(),
      inputType: (el.getAttribute("type") || "").toLowerCase()
    };
  }

  function isElementVisible(el) {
    if (!el) return false;
    if (el.closest && el.closest('[hidden], [aria-hidden="true"]')) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 || rect.height > 0;
  }

  function locateElement(recipe) {
    if (!recipe) return null;

    // 1. Exact ID
    if (recipe.id) {
      const byId = document.getElementById(recipe.id);
      if (byId && isElementVisible(byId)) return byId;
    }

    // 2. Exact name attribute (prefer visible element; for radio groups return first matching radio)
    if (recipe.name) {
      const matches = Array.from(document.querySelectorAll(`[name="${CSS.escape(recipe.name)}"]`));
      const visible = matches.filter(isElementVisible);
      if (visible.length > 0) return visible[0];
    }

    // 3. aria-label
    if (recipe.ariaLabel) {
      const byAria = document.querySelector(`[aria-label="${CSS.escape(recipe.ariaLabel)}"]`);
      if (byAria && isElementVisible(byAria)) return byAria;
    }

    // 4. Associated <label> text
    if (recipe.labelText) {
      const targetNorm = recipe.labelText.trim().toLowerCase();
      for (const lbl of document.querySelectorAll("label")) {
        if ((lbl.textContent || "").trim().toLowerCase() === targetNorm) {
          const forId = lbl.getAttribute("for");
          if (forId) {
            const target = document.getElementById(forId);
            if (target && isElementVisible(target)) return target;
          }
          const nested = lbl.querySelector("input, select, textarea");
          if (nested && isElementVisible(nested)) return nested;
        }
      }
    }

    // 5. Fallback CSS path
    if (recipe.cssPath) {
      try {
        const byCss = document.querySelector(recipe.cssPath);
        if (byCss && isElementVisible(byCss)) return byCss;
      } catch {
        // Ignore invalid CSS path
      }
    }
    return null;
  }

  function waitForElement(recipe, timeoutMs = 1000) {
    const immediate = locateElement(recipe);
    if (immediate && !immediate.disabled) return Promise.resolve(immediate);

    return new Promise((resolve) => {
      let settled = false;
      const done = (el) => {
        if (settled) return;
        settled = true;
        observer.disconnect();
        clearTimeout(timer);
        resolve(el);
      };
      const observer = new MutationObserver(() => {
        const found = locateElement(recipe);
        if (found && !found.disabled) done(found);
      });
      observer.observe(document.documentElement, {
        childList: true,
        subtree: true,
        attributes: true
      });
      const timer = setTimeout(() => done(locateElement(recipe)), timeoutMs);
    });
  }

  function setNativeValue(el, value) {
    const proto =
      el.tagName === "TEXTAREA"
        ? HTMLTextAreaElement.prototype
        : el.tagName === "SELECT"
          ? HTMLSelectElement.prototype
          : HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
    if (descriptor && descriptor.set) {
      descriptor.set.call(el, value);
    } else {
      el.value = value;
    }
  }

  function dispatchFrameworkEvents(el) {
    el.dispatchEvent(new Event("focus", { bubbles: true }));
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  function formatDateValue(rawVal, dateFormat) {
    const str = String(rawVal ?? "").trim();
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(str);
    if (!m || !dateFormat) return str;
    const [, y, mm, dd] = m;
    if (dateFormat === "DD-MM-YYYY") return `${dd}-${mm}-${y}`;
    if (dateFormat === "MM/DD/YYYY") return `${mm}/${dd}/${y}`;
    if (dateFormat === "MM-DD-YYYY") return `${mm}-${dd}-${y}`;
    return str;
  }

  function applyValueToElement(el, rawValue, recipe) {
    if (!el || isForbiddenSubmitOrNavElement(el)) return false;
    if (rawValue === undefined || rawValue === null) return false;

    const tag = el.tagName.toUpperCase();
    const type = (el.getAttribute("type") || "").toLowerCase();

    // Radio group (e.g., Yes/No or Business/Individual)
    if (tag === "INPUT" && type === "radio") {
      const desired =
        typeof rawValue === "boolean" ? (rawValue ? "yes" : "no") : String(rawValue).trim().toLowerCase();
      const groupName = el.getAttribute("name") || recipe.name;
      const radios = groupName
        ? Array.from(document.querySelectorAll(`input[type="radio"][name="${CSS.escape(groupName)}"]`))
        : [el];

      for (const r of radios) {
        const valNorm = (r.value || "").trim().toLowerCase();
        const lblNorm = findLabelTextForElement(r).toLowerCase();
        const isYesMatch = desired === "yes" && (valNorm === "yes" || valNorm === "true" || valNorm === "y" || valNorm === "1" || lblNorm === "yes");
        const isNoMatch = desired === "no" && (valNorm === "no" || valNorm === "false" || valNorm === "n" || valNorm === "0" || lblNorm === "no");
        if (valNorm === desired || lblNorm === desired || isYesMatch || isNoMatch) {
          r.checked = true;
          r.click();
          dispatchFrameworkEvents(r);
          return true;
        }
      }
      return false;
    }

    // Checkbox
    if (tag === "INPUT" && type === "checkbox") {
      const checked = Boolean(rawValue);
      if (el.checked !== checked) {
        el.checked = checked;
        dispatchFrameworkEvents(el);
      }
      return true;
    }

    // Select dropdown
    if (tag === "SELECT") {
      const desired = String(rawValue).trim().toLowerCase();
      if (!desired) return false;
      const options = Array.from(el.options);
      const match =
        options.find((o) => o.value.trim().toLowerCase() === desired) ||
        options.find((o) => (o.textContent || "").trim().toLowerCase() === desired) ||
        options.find((o) => (o.textContent || "").trim().toLowerCase().startsWith(desired));
      if (match) {
        setNativeValue(el, match.value);
        dispatchFrameworkEvents(el);
        return true;
      }
      return false;
    }

    // Standard text / tel / number / date / textarea
    const formatted = recipe.dateFormat ? formatDateValue(rawValue, recipe.dateFormat) : String(rawValue);
    setNativeValue(el, formatted);
    dispatchFrameworkEvents(el);
    return true;
  }

  async function fillWizardPage(pageMapping, values) {
    const fieldEntries = Object.entries(pageMapping.fields || {});
    if (!fieldEntries.length) return { ok: false, filledCount: 0, error: "No mapped fields" };

    // Sequential Conditional Execution:
    // 1. Trigger parent Yes/No fields FIRST so dependent child inputs mount in the DOM.
    const parentEntries = fieldEntries.filter(([name]) => CONDITIONAL_PARENT_FIELDS.has(name));
    const childEntries = fieldEntries.filter(([name]) => !CONDITIONAL_PARENT_FIELDS.has(name));

    let filledCount = 0;

    for (const [fieldName, recipe] of parentEntries) {
      if (!(fieldName in values)) continue;
      const el = await waitForElement(recipe, 500);
      if (el && applyValueToElement(el, values[fieldName], recipe)) {
        filledCount += 1;
      }
    }

    // 2. Populate all remaining & dynamically revealed child inputs (waiting up to 1000ms each)
    for (const [fieldName, recipe] of childEntries) {
      if (!(fieldName in values)) continue;
      const val = values[fieldName];
      if (val === "" || val === null || val === undefined) continue;
      const el = await waitForElement(recipe, parentEntries.length > 0 ? 1000 : 250);
      if (el && applyValueToElement(el, val, recipe)) {
        filledCount += 1;
      }
    }

    return { ok: true, filledCount };
  }

  async function fillVisibleFields(stageMappings, stageValues) {
    const pageEntries = Object.entries(stageMappings || {});
    if (!pageEntries.length) {
      return { ok: false, filledCount: 0, error: "No mapped fields for this stage yet." };
    }

    let filledCount = 0;
    const filledPages = new Set();
    const triggeredPages = new Set();

    // 1. Trigger any currently visible conditional parent fields FIRST
    for (const [pageId, pageMapping] of pageEntries) {
      const values = (stageValues && stageValues[pageId]) || {};
      const fields = Object.entries((pageMapping && pageMapping.fields) || {});
      for (const [fieldName, recipe] of fields) {
        if (!CONDITIONAL_PARENT_FIELDS.has(fieldName) || !(fieldName in values)) continue;
        const el = locateElement(recipe);
        if (el && !el.disabled && applyValueToElement(el, values[fieldName], recipe)) {
          filledCount += 1;
          filledPages.add(pageId);
          triggeredPages.add(pageId);
        }
      }
    }

    // 2. Fill all currently visible child/standard fields across the stage (waiting briefly on triggered pages)
    for (const [pageId, pageMapping] of pageEntries) {
      const values = (stageValues && stageValues[pageId]) || {};
      const fields = Object.entries((pageMapping && pageMapping.fields) || {});
      const pageTriggered = triggeredPages.has(pageId);
      for (const [fieldName, recipe] of fields) {
        if (CONDITIONAL_PARENT_FIELDS.has(fieldName) || !(fieldName in values)) continue;
        const val = values[fieldName];
        if (val === "" || val === null || val === undefined) continue;
        const el = pageTriggered ? await waitForElement(recipe, 900) : locateElement(recipe);
        if (el && !el.disabled && applyValueToElement(el, val, recipe)) {
          filledCount += 1;
          filledPages.add(pageId);
        }
      }
    }

    const detectedPage =
      Array.from(filledPages)[0] || detectActiveWizardPage(stageMappings) || "";
    return {
      ok: true,
      filledCount,
      filledPages: Array.from(filledPages),
      detectedPage
    };
  }

  function detectActiveWizardPage(pagesOverride) {
    const pages = pagesOverride || currentMappings.pages || {};
    const visibleText = (document.body?.innerText || "").toLowerCase();
    const urlStr = window.location.href.toLowerCase();

    let bestPage = "";
    let bestScore = 0;

    for (const [pageId, spec] of Object.entries(pages)) {
      if (!spec) continue;
      const recipes = Object.values(spec.fields || {});
      const visibleCount = recipes.filter((r) => locateElement(r) !== null).length;
      const anchor = (spec.anchorText || "").trim().toLowerCase();
      const urlFrag = (spec.urlFragment || "").trim().toLowerCase();
      const anchorHit = Boolean(anchor && visibleText.includes(anchor));
      const urlHit = Boolean(urlFrag && urlStr.includes(urlFrag));

      // Visible mapped inputs on screen are the strongest signal (prevents shared headers masking A2-A4)
      let score = visibleCount * 100;
      if (anchorHit) score += 10;
      if (urlHit) score += 15;

      if (score > bestScore) {
        bestScore = score;
        bestPage = pageId;
      }
    }
    return bestPage;
  }

  function notifyDetectedPageIfChanged() {
    const detected = detectActiveWizardPage();
    if (detected && detected !== lastDetectedPageId) {
      lastDetectedPageId = detected;
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
        chrome.runtime.sendMessage({ type: "WIZARD_PAGE_DETECTED", pageId: detected }).catch(() => {});
      }
    }
    return detected;
  }

  // Point-and-Click Picker UI
  function stopPicker() {
    pickState = null;
    if (highlightEl) highlightEl.style.outline = "";
    highlightEl = null;
    if (bannerEl) bannerEl.remove();
    bannerEl = null;
    document.removeEventListener("mouseover", onPickHover, true);
    document.removeEventListener("click", onPickClick, true);
    document.removeEventListener("keydown", onPickKeydown, true);
  }

  function onPickHover(e) {
    if (!pickState) return;
    if (highlightEl) highlightEl.style.outline = "";
    highlightEl = e.target;
    if (highlightEl && highlightEl.style) {
      highlightEl.style.outline = "3px solid #2563eb";
    }
  }

  function onPickKeydown(e) {
    if (e.key === "Escape") stopPicker();
  }

  function resolvePickInputTarget(target) {
    if (!target || !target.matches) return target;
    if (target.matches("input, select, textarea")) return target;
    // Clicking a <label for="fieldId"> resolves cleanly to its linked input!
    const lbl = target.tagName === "LABEL" ? target : target.closest?.("label");
    if (lbl) {
      const forId = lbl.getAttribute("for");
      if (forId) {
        const linked = document.getElementById(forId);
        if (linked && linked.matches("input, select, textarea")) return linked;
      }
      const nested = lbl.querySelector("input, select, textarea");
      if (nested) return nested;
    }
    const closestInput = target.closest?.(
      "input, select, textarea, [role='combobox'], [role='textbox'], [role='radio']"
    );
    if (closestInput) return closestInput;
    return target.querySelector?.("input, select, textarea") || target;
  }

  function onPickClick(e) {
    if (!pickState) return;
    e.preventDefault();
    e.stopPropagation();

    const target = e.target;
    const state = pickState;
    stopPicker();

    if (state.mode === "anchor") {
      const anchorText = (target.textContent || "").trim().slice(0, 120);
      chrome.runtime
        .sendMessage({
          type: "ANCHOR_PICKED",
          pageId: state.pageId,
          anchorText,
          origin: window.location.origin
        })
        .catch(() => {});
      return;
    }

    const inputEl = resolvePickInputTarget(target);
    if (isForbiddenSubmitOrNavElement(inputEl)) {
      return;
    }
    const heading = document.querySelector("h1, h2, h3");
    const recipe = buildSelectorRecipe(inputEl, state.field);
    chrome.runtime
      .sendMessage({
        type: "FIELD_PICKED",
        field: state.field,
        recipe,
        origin: window.location.origin,
        headingHint: heading ? (heading.textContent || "").trim().slice(0, 120) : ""
      })
      .catch(() => {});
  }

  function startPicker(state, bannerText) {
    stopPicker();
    pickState = state;
    if (window === window.top && document.body) {
      bannerEl = document.createElement("div");
      bannerEl.textContent = bannerText;
      Object.assign(bannerEl.style, {
        position: "fixed",
        top: "8px",
        left: "50%",
        transform: "translateX(-50%)",
        zIndex: "2147483647",
        background: "#1d4ed8",
        color: "#ffffff",
        padding: "8px 14px",
        borderRadius: "8px",
        fontFamily: "Segoe UI, system-ui, sans-serif",
        fontSize: "13px",
        fontWeight: "600",
        boxShadow: "0 6px 20px rgba(0,0,0,0.3)",
        pointerEvents: "none"
      });
      document.body.appendChild(bannerEl);
    }
    document.addEventListener("mouseover", onPickHover, true);
    document.addEventListener("click", onPickClick, true);
    document.addEventListener("keydown", onPickKeydown, true);
  }

  // Watch DOM & URL transitions for automatic wizard step detection
  if (typeof MutationObserver !== "undefined" && document.documentElement) {
    const pageObserver = new MutationObserver(() => notifyDetectedPageIfChanged());
    pageObserver.observe(document.documentElement, { childList: true, subtree: true });
    window.addEventListener("hashchange", () => notifyDetectedPageIfChanged());
    window.addEventListener("popstate", () => notifyDetectedPageIfChanged());
  }

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (!msg || !msg.type) return false;
      if (msg.type === "PING") {
        sendResponse({
          ok: true,
          isTop: window === window.top,
          origin: window.location.origin,
          pageId: detectActiveWizardPage()
        });
        return false;
      }
      if (msg.type === "CANCEL_PICK") {
        stopPicker();
        sendResponse({ ok: true });
        return false;
      }
      if (msg.type === "SYNC_MAPPINGS") {
        currentMappings = msg.mappings || { origin: "", pages: {} };
        persistMappingsLocal(currentMappings);
        const pageId = notifyDetectedPageIfChanged();
        sendResponse({ ok: true, pageId });
        return false;
      }
      if (msg.type === "START_FIELD_PICK") {
        startPicker(
          { mode: "field", field: msg.field },
          `JeffAutomation Mapper: Click the "${msg.field}" field on this page (Esc to cancel)`
        );
        sendResponse({ ok: true });
        return false;
      }
      if (msg.type === "START_ANCHOR_PICK") {
        startPicker(
          { mode: "anchor", pageId: msg.pageId },
          `JeffAutomation Mapper: Click the unique heading for ${msg.pageId} (Esc to cancel)`
        );
        sendResponse({ ok: true });
        return false;
      }
      if (msg.type === "FILL_WIZARD_PAGE") {
        fillWizardPage(msg.mapping, msg.values || {})
          .then((res) => sendResponse(res))
          .catch((err) => sendResponse({ ok: false, error: String(err) }));
        return true; // Async response
      }
      if (msg.type === "FILL_VISIBLE_FIELDS") {
        if (msg.stageMappings) {
          currentMappings = {
            ...currentMappings,
            pages: { ...(currentMappings.pages || {}), ...msg.stageMappings }
          };
          persistMappingsLocal(currentMappings);
        }
        fillVisibleFields(msg.stageMappings || {}, msg.stageValues || {})
          .then((res) => sendResponse(res))
          .catch((err) => sendResponse({ ok: false, error: String(err) }));
        return true; // Async response
      }
      return false;
    });
  }

  // Export internals for offline Node/DOM unit tests when loaded outside Chrome
  if (typeof window !== "undefined") {
    window.__JEFF_AUTOMATION_CONTENT__ = {
      isForbiddenSubmitOrNavElement,
      buildSelectorRecipe,
      locateElement,
      fillWizardPage,
      detectActiveWizardPage,
      setMappings: (m) => {
        currentMappings = m;
      }
    };
  }
})();
