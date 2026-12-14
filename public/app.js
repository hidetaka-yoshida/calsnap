(() => {
  const DEFAULT_PFC_PRESETS = {
    standard: { label: "標準（厚労省基準）", p_min: 13, p_max: 20, f_min: 20, f_max: 30, c_min: 50, c_max: 65 },
    diet: { label: "減量・引き締め", p_min: 20, p_max: 30, f_min: 15, f_max: 25, c_min: 45, c_max: 55 },
    muscle: { label: "筋力維持・増量", p_min: 25, p_max: 35, f_min: 15, f_max: 25, c_min: 45, c_max: 55 },
    low_carb: { label: "ゆる糖質オフ", p_min: 20, p_max: 30, f_min: 30, f_max: 40, c_min: 30, c_max: 45 },
  };

  const state = {
    period: "day",
    date: toLocalDateStr(new Date()),
    portion: "normal",
    inputTab: "photo",
    imageDataUrl: "",
    imageFilename: "",
    colorProfile: null,
    lastSource: "dictionary",
    selectedPfcPreset: "standard",
    suggestImageDataUrl: "",
    lastSummary: null,
    lastSuggestResult: null,
    settings: {
      bmr: 1500,
      target_calories: 1800,
      use_ai: false,
      vertex_ai_available: false,
      ai_model: "gemini-3.1-flash-lite",
      pfc_preset: "standard",
      pfc_preset_label: "標準（厚労省基準）",
      p_min: 13,
      p_max: 20,
      f_min: 20,
      f_max: 30,
      c_min: 50,
      c_max: 65,
      pfc_presets: DEFAULT_PFC_PRESETS,
    },
  };

  function toLocalDateStr(d) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function toLocalDatetimeStr(d) {
    const base = toLocalDateStr(d);
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    return `${base}T${hh}:${mm}`;
  }

  function defaultMealTypeForDate(d) {
    const h = d.getHours();
    if (h >= 4 && h < 10) return "朝食";
    if (h >= 10 && h < 15) return "昼食";
    if (h >= 15 && h < 17) return "間食";
    return "夕食";
  }

  function applyDefaultMealTimeAndType() {
    const now = new Date();
    document.getElementById("mealDatetime").value = toLocalDatetimeStr(now);
    document.getElementById("mealType").value = defaultMealTypeForDate(now);
  }

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), 3000);
  }

  async function api(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    if (res.status === 401) {
      document.getElementById("authOverlay").classList.remove("hidden");
      throw new Error("AUTH_REQUIRED");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || `HTTP ${res.status}`);
      err.userMessage = data.error || "";
      throw err;
    }
    return data;
  }

  const INSTALL_DISMISSED_KEY = "calsnap_install_dismissed";
  let deferredInstallPrompt = null;

  function isStandaloneMode() {
    return (
      window.matchMedia("(display-mode: standalone)").matches ||
      window.navigator.standalone === true
    );
  }

  function isIosBrowser() {
    return /iPhone|iPad|iPod/i.test(navigator.userAgent);
  }

  function isMobileBrowser() {
    return isIosBrowser() || /Android/i.test(navigator.userAgent);
  }

  function updateInstallUi() {
    const banner = document.getElementById("installBanner");
    const bannerDesc = document.getElementById("installBannerDesc");
    const bannerBtn = document.getElementById("installBannerBtn");
    const settingsBtn = document.getElementById("installAppBtn");
    const guideText = document.getElementById("installGuideText");

    if (isStandaloneMode()) {
      banner.classList.add("hidden");
      settingsBtn.classList.add("hidden");
      guideText.textContent = "✅ ホーム画面のアプリとして起動中です。";
      return;
    }

    settingsBtn.classList.remove("hidden");
    if (deferredInstallPrompt) {
      guideText.textContent = "ボタンを押すとブラウザの「ホーム画面に追加」ダイアログが開きます。";
      bannerDesc.textContent = "1タップですぐに食事を記録できます";
      bannerBtn.textContent = "追加";
    } else if (isIosBrowser()) {
      guideText.textContent = "Safari下部の共有ボタン（□↑）→「ホーム画面に追加」をタップしてください。";
      bannerDesc.textContent = "共有ボタン（□↑）→「ホーム画面に追加」";
      bannerBtn.textContent = "手順";
    } else {
      guideText.textContent = "ブラウザのメニュー（⋮）から「ホーム画面に追加」または「アプリをインストール」を選択できます。";
      bannerDesc.textContent = "メニューから「ホーム画面に追加」できます";
      bannerBtn.textContent = "方法";
    }

    const dismissed = localStorage.getItem(INSTALL_DISMISSED_KEY) === "1";
    const shouldShowBanner = !dismissed && (Boolean(deferredInstallPrompt) || isMobileBrowser());
    banner.classList.toggle("hidden", !shouldShowBanner);
  }

  async function triggerInstallAction() {
    if (deferredInstallPrompt) {
      deferredInstallPrompt.prompt();
      const { outcome } = await deferredInstallPrompt.userChoice.catch(() => ({ outcome: "dismissed" }));
      deferredInstallPrompt = null;
      if (outcome === "accepted") {
        localStorage.setItem(INSTALL_DISMISSED_KEY, "1");
        showToast("ホーム画面に追加しました");
      }
      updateInstallUi();
      return;
    }
    if (isIosBrowser()) {
      showToast("画面下の共有ボタン（□↑）→「ホーム画面に追加」をタップしてください");
    } else {
      showToast("ブラウザ右上のメニュー（⋮）→「ホーム画面に追加」を選択してください");
    }
  }

  // --- Initialization ---
  document.addEventListener("DOMContentLoaded", async () => {
    applyDefaultMealTimeAndType();
    document.getElementById("datePicker").value = state.date;

    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
    window.addEventListener("beforeinstallprompt", (e) => {
      e.preventDefault();
      deferredInstallPrompt = e;
      updateInstallUi();
    });
    window.addEventListener("appinstalled", () => {
      deferredInstallPrompt = null;
      localStorage.setItem(INSTALL_DISMISSED_KEY, "1");
      updateInstallUi();
    });

    bindEvents();
    updateInstallUi();
    const authStatus = await api("/api/auth/status").catch(() => ({
      auth_mode: "none",
      auth_required: false,
      authenticated: true,
    }));
    if (authStatus.auth_required && !authStatus.authenticated) {
      showAuthOverlay(authStatus);
      return;
    }
    applyAuthenticatedUser(authStatus);
    await loadSettings();
    await refreshSummary();
  });

  function applyAuthenticatedUser(authStatus) {
    const logoutBtn = document.getElementById("logoutBtn");
    const userBadge = document.getElementById("userBadge");
    if (authStatus.auth_required) {
      logoutBtn.classList.remove("hidden");
    }
    if (authStatus.user && authStatus.user.name) {
      userBadge.textContent = `👤 ${authStatus.user.name}`;
      userBadge.classList.remove("hidden");
    }
  }

  function showAuthOverlay(authStatus) {
    const overlay = document.getElementById("authOverlay");
    const desc = document.getElementById("authDesc");
    const googleWrap = document.getElementById("googleSignInWrap");
    const passForm = document.getElementById("authForm");
    overlay.classList.remove("hidden");

    if (authStatus.auth_mode === "google" && authStatus.google_client_id) {
      desc.textContent = "Googleアカウントでログインして個人の記録を利用します";
      googleWrap.classList.remove("hidden");
      passForm.classList.add("hidden");
      initGoogleSignIn(authStatus.google_client_id);
    } else {
      desc.textContent = "パスコードを入力してロックを解除してください";
      passForm.classList.remove("hidden");
      googleWrap.classList.add("hidden");
    }
  }

  function initGoogleSignIn(clientId) {
    const renderBtn = () => {
      if (!window.google || !window.google.accounts || !window.google.accounts.id) return;
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: async (response) => {
          const errEl = document.getElementById("authError");
          errEl.classList.add("hidden");
          try {
            const res = await fetch("/api/auth/google", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ id_token: response.credential }),
            });
            const data = await res.json();
            if (!res.ok) {
              errEl.textContent = data.error || "ログインに失敗しました";
              errEl.classList.remove("hidden");
              return;
            }
            document.getElementById("authOverlay").classList.add("hidden");
            applyAuthenticatedUser({ auth_required: true, user: data.user });
            await loadSettings();
            await refreshSummary();
          } catch (err) {
            errEl.textContent = "通信エラーが発生しました";
            errEl.classList.remove("hidden");
          }
        },
      });
      const container = document.getElementById("googleBtnContainer");
      container.innerHTML = "";
      window.google.accounts.id.renderButton(container, {
        theme: "outline",
        size: "large",
        width: 260,
        locale: "ja",
      });
    };

    if (window.google && window.google.accounts) {
      renderBtn();
      return;
    }
    if (!document.getElementById("gisScript")) {
      const s = document.createElement("script");
      s.id = "gisScript";
      s.src = "https://accounts.google.com/gsi/client";
      s.async = true;
      s.defer = true;
      s.onload = renderBtn;
      document.head.appendChild(s);
    }
  }

  function bindEvents() {
    // Input mode tabs
    document.querySelectorAll("[data-input-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.inputTab = btn.dataset.inputTab;
        document.querySelectorAll("[data-input-tab]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById("textPanel").classList.toggle("hidden", state.inputTab !== "text");
        document.getElementById("photoPanel").classList.toggle("hidden", state.inputTab !== "photo");
      });
    });

    // Quick chips
    document.querySelectorAll("[data-quick]").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.getElementById("mealQuery").value = chip.dataset.quick;
        runEstimate("text", false);
      });
    });

    // Portion buttons
    document.querySelectorAll("[data-portion]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.portion = btn.dataset.portion;
        document.querySelectorAll("[data-portion]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        if (state.inputTab === "text" && document.getElementById("mealQuery").value.trim()) {
          runEstimate("text", false);
        } else if (state.inputTab === "photo" && state.imageDataUrl) {
          runEstimate("photo", false);
        }
      });
    });

    document.getElementById("estimateTextBtn").addEventListener("click", () => runEstimate("text", false));
    document.getElementById("estimateTextAiBtn").addEventListener("click", () => runEstimate("text", true));
    document.getElementById("mealQuery").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        runEstimate("text", false);
      }
    });

    document.getElementById("estimatePhotoBtn").addEventListener("click", () => runEstimate("photo", false));
    document.getElementById("estimatePhotoAiBtn").addEventListener("click", () => runEstimate("photo", true));

    // Photo drop, direct camera & album input
    const dropZone = document.getElementById("dropZone");
    const photoInput = document.getElementById("photoInput");
    const cameraInput = document.getElementById("cameraInput");

    document.getElementById("cameraBtn").addEventListener("click", () => cameraInput.click());
    document.getElementById("albumBtn").addEventListener("click", () => photoInput.click());

    cameraInput.addEventListener("change", () => {
      const file = cameraInput.files && cameraInput.files[0];
      if (file) handlePhotoFile(file);
    });

    dropZone.addEventListener("click", (e) => {
      if (e.target.id !== "clearPhotoBtn") {
        photoInput.click();
      }
    });

    document.getElementById("logoutBtn").addEventListener("click", async () => {
      await fetch("/api/auth/logout", { method: "POST" });
      window.location.reload();
    });

    document.getElementById("authForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const passcode = document.getElementById("passcodeInput").value;
      const errEl = document.getElementById("authError");
      errEl.classList.add("hidden");
      try {
        const res = await fetch("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ passcode }),
        });
        if (!res.ok) {
          errEl.textContent = "パスコードが違います";
          errEl.classList.remove("hidden");
          return;
        }
        document.getElementById("authOverlay").classList.add("hidden");
        document.getElementById("passcodeInput").value = "";
        await loadSettings();
        await refreshSummary();
      } catch (err) {
        errEl.textContent = "通信エラーが発生しました";
        errEl.classList.remove("hidden");
      }
    });

    dropZone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropZone.classList.add("dragover");
    });

    dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));

    dropZone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropZone.classList.remove("dragover");
      const file = e.dataTransfer.files && e.dataTransfer.files[0];
      if (file) handlePhotoFile(file);
    });

    photoInput.addEventListener("change", () => {
      const file = photoInput.files && photoInput.files[0];
      if (file) handlePhotoFile(file);
    });

    document.getElementById("clearPhotoBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      clearPhoto();
    });

    // Meal form submit
    document.getElementById("mealForm").addEventListener("submit", saveMeal);

    // Edit Meal modal events
    document.getElementById("closeEditMealBtn").addEventListener("click", closeEditMeal);
    document.getElementById("cancelEditMealBtn").addEventListener("click", closeEditMeal);
    document.querySelector("#editMealModal .modal-backdrop").addEventListener("click", closeEditMeal);
    document.getElementById("editMealForm").addEventListener("submit", submitEditMeal);

    // Period tabs & date nav
    document.querySelectorAll("[data-period]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.period = btn.dataset.period;
        document.querySelectorAll("[data-period]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        refreshSummary();
      });
    });

    document.getElementById("prevPeriodBtn").addEventListener("click", () => shiftDate(-1));
    document.getElementById("nextPeriodBtn").addEventListener("click", () => shiftDate(1));
    document.getElementById("todayBtn").addEventListener("click", () => {
      state.date = toLocalDateStr(new Date());
      document.getElementById("datePicker").value = state.date;
      refreshSummary();
    });
    document.getElementById("datePicker").addEventListener("change", (e) => {
      if (e.target.value) {
        state.date = e.target.value;
        refreshSummary();
      }
    });

    // Settings modal
    document.getElementById("openSettingsBtn").addEventListener("click", openSettings);
    document.getElementById("closeSettingsBtn").addEventListener("click", closeSettings);
    document.getElementById("cancelSettingsBtn").addEventListener("click", closeSettings);
    document.querySelector("#settingsModal .modal-backdrop").addEventListener("click", closeSettings);
    document.getElementById("settingsForm").addEventListener("submit", saveSettings);
    document.getElementById("installAppBtn").addEventListener("click", triggerInstallAction);
    document.getElementById("installBannerBtn").addEventListener("click", triggerInstallAction);
    document.getElementById("dismissInstallBannerBtn").addEventListener("click", () => {
      localStorage.setItem(INSTALL_DISMISSED_KEY, "1");
      document.getElementById("installBanner").classList.add("hidden");
    });

    // Meal suggestion modal
    document.getElementById("openSuggestBtn").addEventListener("click", openSuggestModal);
    document.getElementById("closeSuggestBtn").addEventListener("click", closeSuggestModal);
    document.querySelector("#suggestModal .modal-backdrop").addEventListener("click", closeSuggestModal);
    document.getElementById("suggestForm").addEventListener("submit", submitSuggestMeals);
    const suggestCamInput = document.getElementById("suggestCameraInput");
    const suggestPhotoInput = document.getElementById("suggestPhotoInput");
    document.getElementById("suggestCameraBtn").addEventListener("click", () => suggestCamInput.click());
    document.getElementById("suggestAlbumBtn").addEventListener("click", () => suggestPhotoInput.click());
    suggestCamInput.addEventListener("change", () => {
      const file = suggestCamInput.files && suggestCamInput.files[0];
      if (file) handleSuggestPhotoFile(file);
    });
    suggestPhotoInput.addEventListener("change", () => {
      const file = suggestPhotoInput.files && suggestPhotoInput.files[0];
      if (file) handleSuggestPhotoFile(file);
    });
    document.getElementById("clearSuggestPhotoBtn").addEventListener("click", clearSuggestPhoto);
    document.getElementById("shareAllSuggestBtn").addEventListener("click", shareAllSuggestions);

    document.getElementById("settingBmr").addEventListener("input", checkBmrTargetWarning);
    document.getElementById("settingTarget").addEventListener("input", checkBmrTargetWarning);

    document.getElementById("calcBmrBtn").addEventListener("click", () => {
      const sex = document.getElementById("calcSex").value;
      const age = Number(document.getElementById("calcAge").value) || 30;
      const h = Number(document.getElementById("calcHeight").value) || 170;
      const w = Number(document.getElementById("calcWeight").value) || 65;
      // Mifflin-St Jeor equation
      const bmr = Math.round(10 * w + 6.25 * h - 5 * age + (sex === "male" ? 5 : -161));
      document.getElementById("settingBmr").value = bmr;
      document.getElementById("settingTarget").value = Math.round(bmr * 1.25);
      checkBmrTargetWarning();
      showToast(`基礎代謝量を ${bmr} kcal として計算しました`);
    });

    document.querySelectorAll("[data-goal]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const bmr = Number(document.getElementById("settingBmr").value) || 1500;
        const mult = { diet: 1.15, maintain: 1.35, bulk: 1.55 }[btn.dataset.goal] || 1.25;
        document.getElementById("settingTarget").value = Math.round(bmr * mult);
        checkBmrTargetWarning();
      });
    });

    // PFC preset chips & custom input sync
    document.querySelectorAll("[data-pfc-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.pfcPreset;
        const presets = state.settings.pfc_presets || DEFAULT_PFC_PRESETS;
        const pr = presets[key];
        if (!pr) return;
        state.selectedPfcPreset = key;
        document.getElementById("settingPMin").value = pr.p_min;
        document.getElementById("settingPMax").value = pr.p_max;
        document.getElementById("settingFMin").value = pr.f_min;
        document.getElementById("settingFMax").value = pr.f_max;
        document.getElementById("settingCMin").value = pr.c_min;
        document.getElementById("settingCMax").value = pr.c_max;
        syncPfcPresetChipHighlight();
      });
    });

    ["settingPMin", "settingPMax", "settingFMin", "settingFMax", "settingCMin", "settingCMax"].forEach((id) => {
      document.getElementById(id).addEventListener("input", () => {
        state.selectedPfcPreset = detectMatchingPfcPreset();
        syncPfcPresetChipHighlight();
      });
    });
  }

  function detectMatchingPfcPreset() {
    const pMin = Number(document.getElementById("settingPMin").value);
    const pMax = Number(document.getElementById("settingPMax").value);
    const fMin = Number(document.getElementById("settingFMin").value);
    const fMax = Number(document.getElementById("settingFMax").value);
    const cMin = Number(document.getElementById("settingCMin").value);
    const cMax = Number(document.getElementById("settingCMax").value);
    const presets = state.settings.pfc_presets || DEFAULT_PFC_PRESETS;
    for (const [key, pr] of Object.entries(presets)) {
      if (
        pMin === pr.p_min &&
        pMax === pr.p_max &&
        fMin === pr.f_min &&
        fMax === pr.f_max &&
        cMin === pr.c_min &&
        cMax === pr.c_max
      ) {
        return key;
      }
    }
    return "custom";
  }

  function syncPfcPresetChipHighlight() {
    document.querySelectorAll("[data-pfc-preset]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.pfcPreset === state.selectedPfcPreset);
    });
  }

  function checkBmrTargetWarning() {
    const bmr = Number(document.getElementById("settingBmr").value) || 0;
    const target = Number(document.getElementById("settingTarget").value) || 0;
    document.getElementById("bmrTargetWarning").classList.toggle("hidden", !(target > 0 && target < bmr));
  }

  function shiftDate(dir) {
    const d = new Date(`${state.date}T12:00:00`);
    if (state.period === "day") {
      d.setDate(d.getDate() + dir);
    } else if (state.period === "week") {
      d.setDate(d.getDate() + dir * 7);
    } else {
      d.setMonth(d.getMonth() + dir);
    }
    state.date = toLocalDateStr(d);
    document.getElementById("datePicker").value = state.date;
    refreshSummary();
  }

  // --- Photo processing (resize + color profile in browser = 0 cost) ---
  function handlePhotoFile(file) {
    state.imageFilename = file.name || "";
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        const maxSide = 512;
        let w = img.width;
        let h = img.height;
        if (w > maxSide || h > maxSide) {
          if (w > h) {
            h = Math.round((h * maxSide) / w);
            w = maxSide;
          } else {
            w = Math.round((w * maxSide) / h);
            h = maxSide;
          }
        }
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, w, h);

        // Extract simple color profile for zero-cost heuristic
        const pixels = ctx.getImageData(0, 0, w, h).data;
        let greenCount = 0;
        let warmCount = 0;
        let brightSum = 0;
        const totalPx = pixels.length / 4;
        for (let i = 0; i < pixels.length; i += 4) {
          const r = pixels[i];
          const g = pixels[i + 1];
          const b = pixels[i + 2];
          brightSum += (r + g + b) / (3 * 255);
          if (g > r + 12 && g > b + 12) greenCount++;
          if (r > b + 25 && r >= g) warmCount++;
        }
        state.colorProfile = {
          green_ratio: Number((greenCount / totalPx).toFixed(3)),
          warm_ratio: Number((warmCount / totalPx).toFixed(3)),
          brightness: Number((brightSum / totalPx).toFixed(3)),
        };

        state.imageDataUrl = canvas.toDataURL("image/jpeg", 0.72);
        document.getElementById("photoPreview").src = state.imageDataUrl;
        document.getElementById("dropPlaceholder").classList.add("hidden");
        document.getElementById("photoPreviewWrap").classList.remove("hidden");
        runEstimate("photo", false);
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  }

  function clearPhoto() {
    state.imageDataUrl = "";
    state.imageFilename = "";
    state.colorProfile = null;
    document.getElementById("photoInput").value = "";
    document.getElementById("cameraInput").value = "";
    document.getElementById("photoPreview").src = "";
    document.getElementById("photoPreviewWrap").classList.add("hidden");
    document.getElementById("dropPlaceholder").classList.remove("hidden");
  }

  function setEstimateButtonsLoading(isLoading, forceAi) {
    const ids = ["estimatePhotoBtn", "estimatePhotoAiBtn", "estimateTextBtn", "estimateTextAiBtn"];
    ids.forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.disabled = isLoading;
    });
    if (forceAi) {
      const activeAiBtn = document.getElementById(
        state.inputTab === "photo" ? "estimatePhotoAiBtn" : "estimateTextAiBtn"
      );
      if (activeAiBtn) {
        activeAiBtn.textContent = isLoading ? "⏳ AI推定中..." : "✨ AI高精度";
      }
    }
  }

  async function runEstimate(mode, forceAi = false) {
    const query =
      mode === "photo"
        ? document.getElementById("photoHint").value.trim()
        : document.getElementById("mealQuery").value.trim();

    if (forceAi && mode === "photo" && !state.imageDataUrl && !query) {
      showToast("先に写真を撮影・選択するか、補足ヒントを入力してください");
      return;
    }
    if (forceAi && mode === "text" && !query) {
      showToast("メニュー名を入力してください");
      return;
    }

    setEstimateButtonsLoading(true, forceAi);
    try {
      const res = await api("/api/estimate", {
        method: "POST",
        body: JSON.stringify({
          query,
          portion: state.portion,
          image_data_url: mode === "photo" ? state.imageDataUrl : "",
          filename: mode === "photo" ? state.imageFilename : "",
          color_profile: mode === "photo" ? state.colorProfile : null,
          force_ai: forceAi,
        }),
      });

      state.lastSource = res.method || "dictionary";
      document.getElementById("mealName").value = res.matched_name || query || "食事";
      document.getElementById("mealCalories").value = res.calories;
      document.getElementById("mealProtein").value = res.protein;
      document.getElementById("mealFat").value = res.fat;
      document.getElementById("mealCarbs").value = res.carbs;

      const box = document.getElementById("estimateBox");
      box.classList.remove("hidden");
      document.getElementById("estimateNote").textContent = res.note || "概算値を反映しました。";

      const candList = document.getElementById("candidateList");
      candList.innerHTML = "";
      if (Array.isArray(res.candidates) && res.candidates.length > 0) {
        res.candidates.forEach((c) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "candidate-chip";
          btn.textContent = `${c.name} (${c.calories} kcal)`;
          btn.addEventListener("click", () => {
            document.getElementById("mealName").value = c.name;
            document.getElementById("mealCalories").value = c.calories;
            document.getElementById("mealProtein").value = c.protein;
            document.getElementById("mealFat").value = c.fat;
            document.getElementById("mealCarbs").value = c.carbs;
          });
          candList.appendChild(btn);
        });
      }
    } catch (err) {
      showToast(err.userMessage || "概算に失敗しました");
    } finally {
      setEstimateButtonsLoading(false, forceAi);
    }
  }

  async function saveMeal(e) {
    e.preventDefault();
    const payload = {
      name: document.getElementById("mealName").value.trim() || "食事",
      calories: Number(document.getElementById("mealCalories").value) || 0,
      protein: Number(document.getElementById("mealProtein").value) || 0,
      fat: Number(document.getElementById("mealFat").value) || 0,
      carbs: Number(document.getElementById("mealCarbs").value) || 0,
      meal_type: document.getElementById("mealType").value,
      eaten_at: document.getElementById("mealDatetime").value,
      memo: document.getElementById("mealMemo").value.trim(),
      source: state.lastSource,
      image_data_url: state.inputTab === "photo" ? state.imageDataUrl : "",
    };

    try {
      await api("/api/meals", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      showToast("食事を記録しました");
      if (payload.eaten_at) {
        state.date = payload.eaten_at.slice(0, 10);
        document.getElementById("datePicker").value = state.date;
      }
      document.getElementById("mealQuery").value = "";
      document.getElementById("photoHint").value = "";
      document.getElementById("mealMemo").value = "";
      document.getElementById("estimateBox").classList.add("hidden");
      applyDefaultMealTimeAndType();
      clearPhoto();
      await refreshSummary();
    } catch (err) {
      showToast(err.userMessage || "記録の保存に失敗しました");
    }
  }

  function openEditMeal(meal) {
    document.getElementById("editMealId").value = meal.id;
    document.getElementById("editMealName").value = meal.name || "";
    document.getElementById("editMealCalories").value = meal.calories ?? 0;
    document.getElementById("editMealType").value = meal.meal_type || "昼食";
    document.getElementById("editMealProtein").value = meal.protein ?? 0;
    document.getElementById("editMealFat").value = meal.fat ?? 0;
    document.getElementById("editMealCarbs").value = meal.carbs ?? 0;
    document.getElementById("editMealDatetime").value = String(meal.eaten_at || "").slice(0, 16);
    document.getElementById("editMealMemo").value = meal.memo || "";
    document.getElementById("editMealModal").classList.remove("hidden");
  }

  function closeEditMeal() {
    document.getElementById("editMealModal").classList.add("hidden");
  }

  async function submitEditMeal(e) {
    e.preventDefault();
    const id = document.getElementById("editMealId").value;
    if (!id) return;
    const payload = {
      name: document.getElementById("editMealName").value.trim() || "食事",
      calories: Number(document.getElementById("editMealCalories").value) || 0,
      meal_type: document.getElementById("editMealType").value,
      protein: Number(document.getElementById("editMealProtein").value) || 0,
      fat: Number(document.getElementById("editMealFat").value) || 0,
      carbs: Number(document.getElementById("editMealCarbs").value) || 0,
      eaten_at: document.getElementById("editMealDatetime").value,
      memo: document.getElementById("editMealMemo").value.trim(),
    };
    try {
      await api(`/api/meals/${encodeURIComponent(id)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      closeEditMeal();
      showToast("記録を更新しました");
      await refreshSummary();
    } catch (err) {
      showToast(err.userMessage || "更新に失敗しました");
    }
  }

  async function deleteMeal(meal) {
    if (!window.confirm(`「${meal.name}（${meal.calories} kcal）」の記録を削除しますか？`)) {
      return;
    }
    try {
      await api(`/api/meals/${encodeURIComponent(meal.id)}`, { method: "DELETE" });
      showToast("記録を削除しました");
      await refreshSummary();
    } catch (err) {
      showToast("削除に失敗しました");
    }
  }

  // --- Summary & Visualization ---
  async function refreshSummary() {
    try {
      const data = await api(
        `/api/summary?period=${encodeURIComponent(state.period)}&date=${encodeURIComponent(state.date)}`
      );
      state.lastSummary = data;
      renderStatusCards(data);
      renderPeriodStats(data);
      renderChart(data);
      renderMealList(data.meals || []);
    } catch (err) {
      showToast("集計データの取得に失敗しました");
    }
  }

  function renderStatusCards(data) {
    const bmr = data.bmr;
    const target = Math.max(data.target_calories, bmr);
    const val = data.period === "day" ? data.total_calories : data.average_calories;
    const j = data.judgment;

    document.getElementById("statusDateLabel").textContent =
      data.period === "day"
        ? `${data.date} の摂取状況`
        : `${data.start_date} 〜 ${data.end_date} の1日平均`;

    const badge = document.getElementById("judgmentBadge");
    badge.textContent = j.label;
    badge.className = `status-pill ${j.color}`;

    document.getElementById("heroCalories").textContent = val.toLocaleString();
    document.getElementById("heroTarget").textContent = target.toLocaleString();
    document.getElementById("judgmentDetail").textContent = j.detail;

    document.getElementById("bmrMarkerLabel").textContent = `基礎代謝: ${bmr}`;
    document.getElementById("targetMarkerLabel").textContent = `目標: ${target}`;

    const scaleMax = Math.max(target * 1.35, val * 1.1, 2200);
    const pct = (v) => Math.min(100, Math.max(0, (v / scaleMax) * 100));

    document.getElementById("bmrZone").style.width = `${pct(bmr)}%`;
    document.getElementById("bmrLine").style.left = `${pct(bmr)}%`;
    document.getElementById("targetLine").style.left = `${pct(target)}%`;

    const bar = document.getElementById("calorieBar");
    bar.style.width = `${pct(val)}%`;
    const colorMap = {
      green: "var(--green)",
      amber: "var(--amber)",
      blue: "var(--blue)",
      orange: "var(--orange)",
      red: "var(--red)",
      gray: "var(--gray)",
    };
    bar.style.backgroundColor = colorMap[j.color] || "var(--green)";

    // PFC Balance, Target Zones & Deviation Comment
    const p = data.protein || 0;
    const f = data.fat || 0;
    const c = data.carbs || 0;
    const mealCount = (data.meals || []).length;
    const g = data.pfc_guidelines || state.settings;
    const pj = data.pfc_judgment || {
      status: "no_data",
      label: "記録なし",
      color: "gray",
      ratios: { p: 0, f: 0, c: 0 },
      nutrient_status: { p: "none", f: "none", c: "none" },
      comment: "食事を記録すると、ガイドラインに対するPFCバランス診断が表示されます。",
    };

    document.getElementById("pfcPresetBadge").textContent = g.pfc_preset_label || "標準（厚労省基準）";
    document.getElementById("mealCountLabel").textContent = `(${mealCount}件)`;

    const pfcBadge = document.getElementById("pfcJudgmentBadge");
    pfcBadge.textContent = pj.label;
    pfcBadge.className = `status-pill ${pj.color}`;

    document.getElementById("pGuide").textContent = `目安 ${g.p_min}〜${g.p_max}%`;
    document.getElementById("fGuide").textContent = `目安 ${g.f_min}〜${g.f_max}%`;
    document.getElementById("cGuide").textContent = `目安 ${g.c_min}〜${g.c_max}%`;

    const setZone = (elId, lo, hi) => {
      const el = document.getElementById(elId);
      const left = Math.max(0, Math.min(100, lo));
      const width = Math.max(1, Math.min(100 - left, hi - lo));
      el.style.left = `${left}%`;
      el.style.width = `${width}%`;
      el.title = `適正目安: ${lo}% 〜 ${hi}%`;
    };
    setZone("pTargetZone", g.p_min, g.p_max);
    setZone("fTargetZone", g.f_min, g.f_max);
    setZone("cTargetZone", g.c_min, g.c_max);

    const pPct = mealCount > 0 ? pj.ratios.p : 0;
    const fPct = mealCount > 0 ? pj.ratios.f : 0;
    const cPct = mealCount > 0 ? pj.ratios.c : 0;

    const pCal = Math.round(p * 4);
    const fCal = Math.round(f * 9);
    const cCal = Math.round(c * 4);

    const pValEl = document.getElementById("pVal");
    const fValEl = document.getElementById("fVal");
    const cValEl = document.getElementById("cVal");
    pValEl.textContent = `${p.toFixed(1)}g (${pCal}kcal / ${Math.round(pPct)}%)`;
    fValEl.textContent = `${f.toFixed(1)}g (${fCal}kcal / ${Math.round(fPct)}%)`;
    cValEl.textContent = `${c.toFixed(1)}g (${cCal}kcal / ${Math.round(cPct)}%)`;

    const isFullEval = pj.status !== "in_progress" && pj.status !== "no_data";
    const isMajor = (st) => isFullEval && (st === "too_low" || st === "too_high");

    pValEl.classList.toggle("pfc-warn", isMajor(pj.nutrient_status.p));
    fValEl.classList.toggle("pfc-warn", isMajor(pj.nutrient_status.f));
    cValEl.classList.toggle("pfc-warn", isMajor(pj.nutrient_status.c));

    const pBar = document.getElementById("pBar");
    const fBar = document.getElementById("fBar");
    const cBar = document.getElementById("cBar");
    pBar.style.width = `${Math.min(100, pPct)}%`;
    fBar.style.width = `${Math.min(100, fPct)}%`;
    cBar.style.width = `${Math.min(100, cPct)}%`;
    pBar.classList.toggle("pfc-fill-alert", isMajor(pj.nutrient_status.p));
    fBar.classList.toggle("pfc-fill-alert", isMajor(pj.nutrient_status.f));
    cBar.classList.toggle("pfc-fill-alert", isMajor(pj.nutrient_status.c));

    const commentBox = document.getElementById("pfcCommentBox");
    commentBox.textContent = pj.comment;
    commentBox.className = `pfc-comment-box ${pj.color}`;
  }

  function renderPeriodStats(data) {
    const titleEl = document.getElementById("periodTitle");
    if (data.period === "day") {
      titleEl.textContent = data.date;
    } else if (data.period === "week") {
      titleEl.textContent = `${data.start_date} 〜 ${data.end_date}`;
    } else {
      titleEl.textContent = data.date.slice(0, 7);
    }

    document.getElementById("statTotal").textContent = `${data.total_calories.toLocaleString()} kcal`;
    document.getElementById("statAvg").textContent = `${data.average_calories.toLocaleString()} kcal`;
    document.getElementById("statGood").textContent = `${data.good_days} / ${data.recorded_days || data.total_days} 日`;
  }

  function renderChart(data) {
    const container = document.getElementById("chartContainer");
    const legendEl = document.getElementById("chartLegend");
    const bmr = data.bmr;
    const target = Math.max(data.target_calories, bmr);

    const isDay = data.period === "day";
    const isMonth = data.period === "month";

    let items = [];
    if (isDay) {
      const mealColorMap = {
        朝食: "#0ea5e9",
        昼食: "#10b981",
        夕食: "#6366f1",
        間食: "#f59e0b",
      };
      const defaultGroups = ["朝食", "昼食", "夕食", "間食"].map((mt) => ({
        meal_type: mt,
        calories: 0,
        count: 0,
        items: [],
      }));
      const groups = Array.isArray(data.meal_groups) && data.meal_groups.length === 4
        ? data.meal_groups
        : defaultGroups;

      items = groups.map((g) => ({
        label: g.count > 0 ? `${g.meal_type} (${g.count}品)` : g.meal_type,
        calories: g.calories || 0,
        count: g.count || 0,
        color: g.count > 0 ? (mealColorMap[g.meal_type] || "#3b82f6") : "#cbd5e1",
        tooltip:
          g.count > 0
            ? `${g.meal_type}（${g.count}品・計 ${g.calories} kcal）: ${(g.items || []).join("、")}`
            : `${g.meal_type}: 記録なし`,
      }));

      if (legendEl) {
        legendEl.innerHTML =
          `<span class="legend-item"><i class="dot breakfast"></i>朝食</span>` +
          `<span class="legend-item"><i class="dot lunch"></i>昼食</span>` +
          `<span class="legend-item"><i class="dot dinner"></i>夕食</span>` +
          `<span class="legend-item"><i class="dot snack"></i>間食</span>` +
          `<span class="legend-item muted-text">※同じ食事区分の複数品目を合算表示</span>`;
      }
    } else {
      const colorMap = {
        green: "#10b981",
        amber: "#f59e0b",
        blue: "#3b82f6",
        orange: "#f97316",
        red: "#ef4444",
        gray: "#cbd5e1",
      };
      items = (data.days || []).map((d) => ({
        label: isMonth ? d.date.slice(8) : d.label,
        calories: d.calories,
        count: d.count || 0,
        color: colorMap[d.judgment.color] || "#10b981",
        tooltip: `${d.date}: ${d.calories} kcal (${d.judgment.label})`,
      }));

      if (legendEl) {
        legendEl.innerHTML =
          `<span class="legend-item"><i class="dot green"></i>良好</span>` +
          `<span class="legend-item"><i class="dot amber"></i>基礎代謝未満</span>` +
          `<span class="legend-item"><i class="dot orange"></i>やや超過</span>` +
          `<span class="legend-item"><i class="dot red"></i>超過</span>` +
          `<span class="legend-item"><i class="line-legend bmr"></i>基礎代謝</span>` +
          `<span class="legend-item"><i class="line-legend target"></i>目標</span>`;
      }
    }

    const width = isMonth ? Math.max(560, items.length * 20) : isDay ? 360 : Math.max(320, items.length * 46);
    const height = 205;
    const padL = 40;
    const padR = 12;
    const padT = isDay ? 26 : 16;
    const padB = 28;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    const maxItemCal = Math.max(...items.map((i) => i.calories), 0);
    const yMax = isDay
      ? Math.max(maxItemCal * 1.22, Math.round(target * 0.5), 600)
      : Math.max(target * 1.25, maxItemCal * 1.12, 1000);

    const yPos = (val) => padT + plotH - (val / yMax) * plotH;
    const step = plotW / items.length;
    const barW = isDay ? Math.min(48, step * 0.58) : Math.max(8, Math.min(34, step * 0.62));

    const svgStyle = isMonth
      ? `style="display:block; min-width:${width}px;"`
      : `style="display:block; width:100%; max-width:100%;"`;
    let svg = `<svg viewBox="0 0 ${width} ${height}" ${svgStyle} height="${height}" xmlns="http://www.w3.org/2000/svg">`;

    // Horizontal grid lines
    [0, 0.5, 1].forEach((ratio) => {
      const v = Math.round(yMax * ratio);
      const y = yPos(v);
      svg += `<line x1="${padL}" y1="${y}" x2="${width - padR}" y2="${y}" stroke="#e2e8f0" stroke-width="1" />`;
      svg += `<text x="${padL - 6}" y="${y + 4}" text-anchor="end" font-size="10" fill="#64748b">${v}</text>`;
    });

    // Bars
    items.forEach((it, idx) => {
      const x = padL + idx * step + (step - barW) / 2;
      const y = yPos(it.calories);
      const rawH = Math.max(0, padT + plotH - y);
      const drawH = isDay && it.calories === 0 ? 2 : rawH;
      const drawY = isDay && it.calories === 0 ? padT + plotH - 2 : y;

      svg += `<g><title>${escapeXml(it.tooltip)}</title>`;
      svg += `<rect x="${x}" y="${drawY}" width="${barW}" height="${drawH}" rx="4" fill="${it.color}" />`;
      if (isDay && it.calories > 0) {
        svg += `<text x="${x + barW / 2}" y="${Math.max(12, drawY - 6)}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1e293b">${it.calories} kcal</text>`;
      }
      if (!isMonth || idx % 2 === 0) {
        svg += `<text x="${x + barW / 2}" y="${height - 8}" text-anchor="middle" font-size="10" fill="#64748b">${escapeXml(it.label)}</text>`;
      }
      svg += `</g>`;
    });

    // BMR & Target reference lines (for week/month daily comparison)
    if (!isDay) {
      const yBmr = yPos(bmr);
      const yTarget = yPos(target);
      svg += `<line x1="${padL}" y1="${yBmr}" x2="${width - padR}" y2="${yBmr}" stroke="#d97706" stroke-width="1.5" />`;
      svg += `<line x1="${padL}" y1="${yTarget}" x2="${width - padR}" y2="${yTarget}" stroke="#1e293b" stroke-width="1.5" stroke-dasharray="4 3" />`;
    }

    svg += `</svg>`;
    container.innerHTML = svg;
  }

  function escapeXml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderMealList(meals) {
    const list = document.getElementById("mealList");
    list.innerHTML = "";
    if (!meals.length) {
      list.innerHTML = `<p class="muted-text">この期間の食事記録はまだありません。</p>`;
      return;
    }

    meals.slice().reverse().forEach((m) => {
      const item = document.createElement("div");
      item.className = "meal-item";

      const left = document.createElement("div");
      left.className = "meal-left";

      if (m.image_path) {
        const img = document.createElement("img");
        img.src = m.image_path;
        img.className = "meal-thumb";
        img.alt = m.name;
        left.appendChild(img);
      }

      const info = document.createElement("div");
      const title = document.createElement("div");
      title.className = "meal-title";
      title.textContent = m.name;

      const meta = document.createElement("div");
      meta.className = "meal-meta";
      meta.textContent = `${m.eaten_at.replace("T", " ").slice(0, 16)} ・ ${m.meal_type} ・ P:${m.protein}g F:${m.fat}g C:${m.carbs}g`;

      info.appendChild(title);
      info.appendChild(meta);
      if (m.memo) {
        const memoEl = document.createElement("div");
        memoEl.className = "meal-memo";
        memoEl.textContent = `📝 ${m.memo}`;
        info.appendChild(memoEl);
      }
      left.appendChild(info);

      const right = document.createElement("div");
      right.className = "meal-right";

      const kcal = document.createElement("span");
      kcal.className = "meal-kcal";
      kcal.textContent = `${m.calories} kcal`;

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-sm btn-outline";
      editBtn.textContent = "編集";
      editBtn.addEventListener("click", () => openEditMeal(m));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-sm btn-outline";
      delBtn.textContent = "削除";
      delBtn.addEventListener("click", () => deleteMeal(m));

      right.appendChild(kcal);
      right.appendChild(editBtn);
      right.appendChild(delBtn);

      item.appendChild(left);
      item.appendChild(right);
      list.appendChild(item);
    });
  }

  // --- Settings ---
  async function loadSettings() {
    try {
      state.settings = await api("/api/settings");
      updateModeBadge();
    } catch (err) {
      // ignore
    }
  }

  function updateModeBadge() {
    const badge = document.getElementById("modeBadge");
    const modelName = state.settings.ai_model || "gemini-3.1-flash-lite";
    if (state.settings.use_ai) {
      badge.textContent = `Vertex AI 併用 (${modelName})`;
      badge.classList.add("ai-on");
    } else {
      badge.textContent = "運用コスト: 0円（ローカル推定）";
      badge.classList.remove("ai-on");
    }
  }

  function openSettings() {
    document.getElementById("settingBmr").value = state.settings.bmr;
    document.getElementById("settingTarget").value = state.settings.target_calories;
    document.getElementById("settingUseAi").checked = Boolean(state.settings.use_ai);
    document.getElementById("settingPMin").value = state.settings.p_min ?? 13;
    document.getElementById("settingPMax").value = state.settings.p_max ?? 20;
    document.getElementById("settingFMin").value = state.settings.f_min ?? 20;
    document.getElementById("settingFMax").value = state.settings.f_max ?? 30;
    document.getElementById("settingCMin").value = state.settings.c_min ?? 50;
    document.getElementById("settingCMax").value = state.settings.c_max ?? 65;
    state.selectedPfcPreset = state.settings.pfc_preset || detectMatchingPfcPreset();
    syncPfcPresetChipHighlight();

    document.getElementById("aiModelName").textContent = state.settings.ai_model || "gemini-3.1-flash-lite";
    document.getElementById("vertexAiStatus").textContent = state.settings.vertex_ai_available
      ? "✅ GCP / Vertex AI 認証環境が検出されています（APIキー不要で利用可能）"
      : "ℹ️ 現在はローカル未認証環境です（Cloud Run デプロイ時または gcloud ADC 設定時に Vertex AI が有効になります）";
    checkBmrTargetWarning();
    updateInstallUi();
    document.getElementById("settingsModal").classList.remove("hidden");
  }

  function closeSettings() {
    document.getElementById("settingsModal").classList.add("hidden");
  }

  async function saveSettings(e) {
    e.preventDefault();
    const pMin = Number(document.getElementById("settingPMin").value) || 13;
    const pMax = Math.max(pMin, Number(document.getElementById("settingPMax").value) || 20);
    const fMin = Number(document.getElementById("settingFMin").value) || 20;
    const fMax = Math.max(fMin, Number(document.getElementById("settingFMax").value) || 30);
    const cMin = Number(document.getElementById("settingCMin").value) || 50;
    const cMax = Math.max(cMin, Number(document.getElementById("settingCMax").value) || 65);

    const payload = {
      bmr: Number(document.getElementById("settingBmr").value) || 1500,
      target_calories: Number(document.getElementById("settingTarget").value) || 1800,
      use_ai: document.getElementById("settingUseAi").checked,
      pfc_preset: state.selectedPfcPreset || "custom",
      p_min: pMin,
      p_max: pMax,
      f_min: fMin,
      f_max: fMax,
      c_min: cMin,
      c_max: cMax,
    };

    try {
      state.settings = await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      updateModeBadge();
      closeSettings();
      showToast("設定を保存しました");
      await refreshSummary();
    } catch (err) {
      showToast("設定の保存に失敗しました");
    }
  }

  // --- Meal Suggestion (Vertex AI) ---
  function detectDefaultSuggestMealType() {
    const groups = state.lastSummary && state.lastSummary.period === "day" ? state.lastSummary.meal_groups : null;
    if (Array.isArray(groups)) {
      const counts = {};
      groups.forEach((g) => {
        counts[g.meal_type] = g.count || 0;
      });
      const h = new Date().getHours();
      if (h < 10 && !counts["朝食"]) return "朝食";
      if (h < 15 && !counts["昼食"]) return "昼食";
      if (h >= 14 && h < 17 && counts["昼食"] > 0 && !counts["間食"]) return "間食";
      if (!counts["夕食"]) return "夕食";
      if (!counts["昼食"]) return "昼食";
      if (!counts["朝食"]) return "朝食";
      return "間食";
    }
    return defaultMealTypeForDate(new Date());
  }

  function openSuggestModal() {
    document.getElementById("suggestMealType").value = detectDefaultSuggestMealType();
    document.getElementById("suggestError").classList.add("hidden");
    const target = Math.max(state.settings.target_calories || 1800, state.settings.bmr || 1500);
    if (state.lastSummary && state.lastSummary.period === "day") {
      const rem = Math.max(0, target - (state.lastSummary.total_calories || 0));
      document.getElementById("suggestContextHint").textContent =
        `${state.lastSummary.date} 残り約 ${rem} kcal ＋ 直近3日間の履歴`;
    } else {
      document.getElementById("suggestContextHint").textContent = "今日の進捗 ＋ 直近3日間の履歴";
    }
    document.getElementById("suggestModal").classList.remove("hidden");
  }

  function closeSuggestModal() {
    document.getElementById("suggestModal").classList.add("hidden");
  }

  function handleSuggestPhotoFile(file) {
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        const maxSide = 512;
        let w = img.width;
        let h = img.height;
        if (w > maxSide || h > maxSide) {
          if (w > h) {
            h = Math.round((h * maxSide) / w);
            w = maxSide;
          } else {
            w = Math.round((w * maxSide) / h);
            h = maxSide;
          }
        }
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        canvas.getContext("2d").drawImage(img, 0, 0, w, h);
        state.suggestImageDataUrl = canvas.toDataURL("image/jpeg", 0.72);
        document.getElementById("suggestPhotoPreview").src = state.suggestImageDataUrl;
        document.getElementById("suggestPhotoPreviewWrap").classList.remove("hidden");
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  }

  function clearSuggestPhoto() {
    state.suggestImageDataUrl = "";
    document.getElementById("suggestCameraInput").value = "";
    document.getElementById("suggestPhotoInput").value = "";
    document.getElementById("suggestPhotoPreview").src = "";
    document.getElementById("suggestPhotoPreviewWrap").classList.add("hidden");
  }

  async function shareTextViaOsOrClipboard(title, text) {
    if (navigator.share) {
      try {
        await navigator.share({ title, text });
        return;
      } catch (err) {
        if (err && err.name === "AbortError") {
          return;
        }
      }
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        showToast("クリップボードにコピーしました（メモ等に貼り付けできます）");
        return;
      } catch (err) {
        // fallback below
      }
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    showToast("クリップボードにコピーしました（メモ等に貼り付けできます）");
  }

  function formatSingleSuggestionText(res, s) {
    return (
      `【CalSnap ${res.meal_type}の献立提案】\n` +
      `${s.name}\n` +
      `目安: ${s.calories} kcal (P:${s.protein}g / F:${s.fat}g / C:${s.carbs}g)\n` +
      `理由: ${s.reason}`
    );
  }

  function shareAllSuggestions() {
    const res = state.lastSuggestResult;
    if (!res || !Array.isArray(res.suggestions) || !res.suggestions.length) return;
    const lines = [
      `【CalSnap ${res.date} ${res.meal_type}の献立提案（目安: 約${res.target_meal_calories} kcal）】`,
      res.summary || "",
      "",
    ];
    res.suggestions.forEach((s, idx) => {
      lines.push(`${idx + 1}. ${s.name} (${s.calories} kcal / P:${s.protein}g F:${s.fat}g C:${s.carbs}g)`);
      lines.push(`   ${s.reason}`);
    });
    shareTextViaOsOrClipboard(`CalSnap ${res.meal_type}の献立提案`, lines.join("\n"));
  }

  async function submitSuggestMeals(e) {
    e.preventDefault();
    const btn = document.getElementById("runSuggestBtn");
    const errEl = document.getElementById("suggestError");
    const resBox = document.getElementById("suggestResultBox");
    errEl.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = "⏳ AIが献立を考案中...";

    try {
      const res = await api("/api/suggest-meals", {
        method: "POST",
        body: JSON.stringify({
          date: toLocalDateStr(new Date()),
          meal_type: document.getElementById("suggestMealType").value,
          query: document.getElementById("suggestQuery").value.trim(),
          image_data_url: state.suggestImageDataUrl,
        }),
      });
      state.lastSuggestResult = res;

      document.getElementById("suggestSummaryMeta").textContent =
        `${res.meal_type}の目安: 約 ${res.target_meal_calories} kcal（1日の残り ${res.remaining_calories} kcal）`;
      document.getElementById("suggestSummaryText").textContent = res.summary || "";
      document.getElementById("suggestModelBadge").textContent = `使用モデル: Vertex AI (${res.model})`;

      const list = document.getElementById("suggestList");
      list.innerHTML = "";
      (res.suggestions || []).forEach((s, idx) => {
        const card = document.createElement("div");
        card.className = "suggest-card";

        const head = document.createElement("div");
        head.className = "suggest-card-head";
        const title = document.createElement("div");
        title.className = "suggest-card-title";
        title.textContent = `${idx + 1}. ${s.name}`;
        const kcal = document.createElement("span");
        kcal.className = "suggest-card-kcal";
        kcal.textContent = `${s.calories} kcal`;
        head.appendChild(title);
        head.appendChild(kcal);

        const pfc = document.createElement("div");
        pfc.className = "suggest-card-pfc";
        pfc.textContent = `P: ${s.protein}g / F: ${s.fat}g / C: ${s.carbs}g`;

        const reason = document.createElement("div");
        reason.className = "suggest-card-reason";
        reason.textContent = s.reason;

        const actions = document.createElement("div");
        actions.className = "suggest-card-actions";
        const shareBtn = document.createElement("button");
        shareBtn.type = "button";
        shareBtn.className = "btn btn-sm btn-outline";
        shareBtn.textContent = "📤 メモ・共有";
        shareBtn.addEventListener("click", () => {
          shareTextViaOsOrClipboard(s.name, formatSingleSuggestionText(res, s));
        });
        actions.appendChild(shareBtn);

        card.appendChild(head);
        card.appendChild(pfc);
        card.appendChild(reason);
        card.appendChild(actions);
        list.appendChild(card);
      });

      resBox.classList.remove("hidden");
    } catch (err) {
      errEl.textContent = err.userMessage || "献立の提案に失敗しました。";
      errEl.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "✨ 献立を3案提案する";
    }
  }
})();
