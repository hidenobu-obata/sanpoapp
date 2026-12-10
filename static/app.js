(() => {
  "use strict";

  const STORAGE_KEYS = {
    HOME: "furatto_home_location_v1",
    FAVORITES: "furatto_favorites_v1",
    THEME: "furatto_theme_v1",
  };

  // デフォルト地点（東京駅：初回表示用。自宅登録や現在地で上書き可能）
  const DEFAULT_POINT = { lat: 35.681236, lon: 139.767125, label: "東京駅周辺（仮スタート）" };

  const state = {
    transport: "walk", // "walk" | "drive"
    mode: "distance",  // "distance" | "duration" | "until_time"
    isLoop: true,
    start: null,
    end: null,
    categories: new Set(["convenience"]),
    preferMajorRoads: false,
    brightNight: false,
    quietStreets: false,
    excludeBearings: [],
    currentRoute: null,
    mapPickMode: null, // null | "start" | "end"
    favorites: [],
    darkTheme: false,
  };

  // Leaflet オブジェクト
  let map;
  let lightTileLayer;
  let darkTileLayer;
  let routeLayer;
  let markersLayer;
  let userLocationMarker = null;

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), 2800);
  }

  function showError(msg) {
    const el = $("errorBanner");
    if (!msg) {
      el.classList.add("hidden");
      el.textContent = "";
      return;
    }
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  function setLoading(flag) {
    $("loadingOverlay").classList.toggle("hidden", !flag);
    $("btnGenerate").disabled = flag;
    $("btnReroll").disabled = flag;
  }

  function initMap() {
    map = L.map("map", { zoomControl: true }).setView([DEFAULT_POINT.lat, DEFAULT_POINT.lon], 15);

    lightTileLayer = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      maxZoom: 19,
    });

    darkTileLayer = L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
      attribution: '&copy; OpenStreetMap &copy; CARTO',
      maxZoom: 19,
    });

    lightTileLayer.addTo(map);
    markersLayer = L.layerGroup().addTo(map);

    map.on("click", async (e) => {
      if (!state.mapPickMode) return;
      const { lat, lng } = e.latlng;
      const target = state.mapPickMode;
      exitMapPickMode();
      let label = `${lat.toFixed(4)}, ${lng.toFixed(4)}`;
      try {
        const res = await fetch(`/api/reverse-geocode?lat=${lat}&lon=${lng}`);
        if (res.ok) {
          const data = await res.json();
          label = data.label || label;
        }
      } catch (_) {}

      if (target === "start") {
        setStartPoint({ lat, lon: lng, label });
        showToast("スタート地点を地図から設定しました");
      } else {
        setEndPoint({ lat, lon: lng, label });
        showToast("ゴール地点を地図から設定しました");
      }
    });
  }

  function applyTheme(isDark) {
    state.darkTheme = isDark;
    document.body.classList.toggle("dark-theme", isDark);
    $("btnThemeToggle").textContent = isDark ? "☀️ 昼間表示" : "🌙 夜間表示";
    if (map) {
      if (isDark) {
        if (map.hasLayer(lightTileLayer)) map.removeLayer(lightTileLayer);
        if (!map.hasLayer(darkTileLayer)) darkTileLayer.addTo(map);
      } else {
        if (map.hasLayer(darkTileLayer)) map.removeLayer(darkTileLayer);
        if (!map.hasLayer(lightTileLayer)) lightTileLayer.addTo(map);
      }
    }
    localStorage.setItem(STORAGE_KEYS.THEME, isDark ? "dark" : "light");
  }

  function makeEmojiIcon(emoji, cls) {
    return L.divIcon({
      className: "",
      html: `<div class="emoji-marker ${cls}">${emoji}</div>`,
      iconSize: [34, 34],
      iconAnchor: [17, 17],
      popupAnchor: [0, -18],
    });
  }

  function setStartPoint(pt, pan = true) {
    state.start = pt;
    $("startInput").value = pt.label;
    $("startCoordInfo").textContent = `設定済み: ${pt.label} (${pt.lat.toFixed(4)}, ${pt.lon.toFixed(4)})`;
    state.excludeBearings = [];
    renderBaseMarkers();
    if (pan && map) {
      map.setView([pt.lat, pt.lon], state.transport === "drive" ? 13 : 15);
    }
  }

  function setEndPoint(pt, pan = true) {
    state.end = pt;
    $("endInput").value = pt.label;
    $("endCoordInfo").textContent = `設定済み: ${pt.label} (${pt.lat.toFixed(4)}, ${pt.lon.toFixed(4)})`;
    renderBaseMarkers();
    if (pan && map) {
      map.panTo([pt.lat, pt.lon]);
    }
  }

  function renderBaseMarkers() {
    if (!markersLayer || state.currentRoute) return;
    markersLayer.clearLayers();
    if (state.start) {
      L.marker([state.start.lat, state.start.lon], { icon: makeEmojiIcon("🏠", "start") })
        .bindPopup(`<strong>スタート</strong><br>${escapeHtml(state.start.label)}`)
        .addTo(markersLayer);
    }
    if (!state.isLoop && state.end) {
      L.marker([state.end.lat, state.end.lon], { icon: makeEmojiIcon("🏁", "end") })
        .bindPopup(`<strong>ゴール</strong><br>${escapeHtml(state.end.label)}`)
        .addTo(markersLayer);
    }
  }

  function enterMapPickMode(mode) {
    state.mapPickMode = mode;
    $("mapPickBanner").classList.remove("hidden");
    $("map").style.cursor = "crosshair";
  }

  function exitMapPickMode() {
    state.mapPickMode = null;
    $("mapPickBanner").classList.add("hidden");
    $("map").style.cursor = "";
  }

  function renderDistancePresets() {
    const presets = state.transport === "drive"
      ? [5, 10, 20, 35, 50]
      : [1, 2, 3, 5, 8];
    const slider = $("distanceSlider");
    const input = $("distanceInput");

    if (state.transport === "drive") {
      slider.min = "3";
      slider.max = "80";
      slider.step = "1";
      if (parseFloat(input.value) < 3) {
        input.value = "10";
        slider.value = "10";
      }
    } else {
      slider.min = "0.5";
      slider.max = "12";
      slider.step = "0.5";
      if (parseFloat(input.value) > 12) {
        input.value = "1.0";
        slider.value = "1.0";
      }
    }

    const currentVal = parseFloat(input.value);
    const container = $("distancePresets");
    container.innerHTML = "";
    presets.forEach((km) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "preset-btn" + (Math.abs(currentVal - km) < 0.05 ? " active" : "");
      btn.textContent = `${km}km`;
      btn.addEventListener("click", () => {
        input.value = km.toFixed(km < 5 ? 1 : 0);
        slider.value = String(km);
        renderDistancePresets();
      });
      container.appendChild(btn);
    });
  }

  function initUntilTimeDefault() {
    const now = new Date();
    const target = new Date(now.getTime() + 50 * 60 * 1000);
    const hh = String(target.getHours()).padStart(2, "0");
    const mm = String(Math.ceil(target.getMinutes() / 5) * 5 % 60).padStart(2, "0");
    $("untilTimeInput").value = `${hh}:${mm}`;
    updateUntilPreview();
  }

  function updateUntilPreview() {
    const val = $("untilTimeInput").value;
    const buf = parseInt($("bufferSelect").value, 10) || 10;
    const el = $("untilPreview");
    if (!val || !val.includes(":")) {
      el.textContent = "時刻を選択してください";
      return;
    }
    const [h, m] = val.split(":").map(Number);
    const now = new Date();
    const target = new Date(now);
    target.setHours(h, m, 0, 0);
    if (target <= now) target.setDate(target.getDate() + 1);
    const diffMin = Math.floor((target - now) / 60000);
    const usable = diffMin - buf;
    if (usable < 8) {
      el.textContent = `⚠️ 残り${diffMin}分（余裕${buf}分を除く）では短すぎます`;
    } else {
      const hrs = Math.floor(usable / 60);
      const mins = usable % 60;
      const durText = hrs > 0 ? `${hrs}時間${mins}分` : `${mins}分`;
      el.textContent = `🕒 いまから約${durText}のコースを自動提案（${val}の${buf}分前着目安）`;
    }
  }

  function checkNightRecommendation() {
    const hour = new Date().getHours();
    if (hour >= 18 || hour < 5) {
      $("nightSuggestNote").classList.remove("hidden");
    }
  }

  async function searchLocation(query, target) {
    if (!query.trim()) return;
    const dropdown = target === "start" ? $("startSearchResults") : $("endSearchResults");
    dropdown.innerHTML = `<div class="search-item">検索中…</div>`;
    dropdown.classList.remove("hidden");
    try {
      const res = await fetch(`/api/geocode?q=${encodeURIComponent(query.trim())}`);
      if (!res.ok) throw new Error("検索に失敗しました");
      const data = await res.json();
      if (!data.results || data.results.length === 0) {
        dropdown.innerHTML = `<div class="search-item">見つかりませんでした。別の駅名や住所をお試しください。</div>`;
        return;
      }
      dropdown.innerHTML = "";
      data.results.forEach((item) => {
        const div = document.createElement("div");
        div.className = "search-item";
        div.textContent = item.display_name;
        div.addEventListener("click", () => {
          const pt = { lat: item.lat, lon: item.lon, label: item.name || item.display_name };
          if (target === "start") setStartPoint(pt);
          else setEndPoint(pt);
          dropdown.classList.add("hidden");
        });
        dropdown.appendChild(div);
      });
    } catch (err) {
      dropdown.innerHTML = `<div class="search-item">エラー: ${escapeHtml(err.message)}</div>`;
    }
  }

  function locateUser(setAsStart = true) {
    if (!navigator.geolocation) {
      showToast("このブラウザはGPS現在地に対応していません");
      return;
    }
    showToast("現在地を取得しています…");
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const lat = pos.coords.latitude;
        const lon = pos.coords.longitude;
        if (userLocationMarker) map.removeLayer(userLocationMarker);
        userLocationMarker = L.circleMarker([lat, lon], {
          radius: 8,
          fillColor: "#2563eb",
          color: "#ffffff",
          weight: 3,
          fillOpacity: 0.9,
        })
          .bindPopup("現在地")
          .addTo(map);

        if (setAsStart) {
          let label = "現在地";
          try {
            const res = await fetch(`/api/reverse-geocode?lat=${lat}&lon=${lon}`);
            if (res.ok) {
              const data = await res.json();
              label = `現在地（${data.label}）`;
            }
          } catch (_) {}
          setStartPoint({ lat, lon, label });
          showToast("現在地をスタート地点に設定しました");
        } else {
          map.setView([lat, lon], 16);
        }
      },
      () => {
        showToast("現在地の取得が許可されませんでした。検索または地図クリックで指定できます。");
      },
      { enableHighAccuracy: true, timeout: 10000 }
    );
  }

  async function generateRoute(isReroll = false) {
    showError("");
    if (!state.start) {
      showError("まずはスタート地点（自宅・現在地・駅名など）を設定してください。");
      return;
    }
    if (!state.isLoop && !state.end) {
      showError("周回OFFの場合は、ゴール地点も指定してください。");
      return;
    }

    if (!isReroll) {
      // 条件変更からの新規検索でも直前の方角だけは避ける
      state.excludeBearings = state.excludeBearings.slice(-2);
    }

    const payload = {
      start_lat: state.start.lat,
      start_lon: state.start.lon,
      start_label: state.start.label,
      is_loop: state.isLoop,
      end_lat: state.isLoop ? state.start.lat : state.end.lat,
      end_lon: state.isLoop ? state.start.lon : state.end.lon,
      end_label: state.isLoop ? state.start.label : state.end.label,
      transport: state.transport,
      mode: state.mode,
      target_distance_km: parseFloat($("distanceInput").value) || 1.0,
      target_duration_min: parseInt($("durationInput").value, 10) || 30,
      until_time: $("untilTimeInput").value || null,
      current_time_iso: new Date().toISOString(),
      buffer_min: parseInt($("bufferSelect").value, 10) || 10,
      categories: Array.from(state.categories),
      prefer_major_roads: state.preferMajorRoads,
      bright_night: state.brightNight,
      quiet_streets: state.quietStreets,
      include_stay_time: $("chkIncludeStay").checked,
      exclude_bearings: state.excludeBearings,
    };

    setLoading(true);
    try {
      const res = await fetch("/api/route/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "ルート生成に失敗しました");
      }

      state.currentRoute = data;
      if (typeof data.bearing === "number") {
        state.excludeBearings.push(data.bearing);
        if (state.excludeBearings.length > 8) state.excludeBearings.shift();
      }

      renderRouteResult(data);
      $("btnReroll").classList.remove("hidden");
      showToast(isReroll ? `🎲 ${data.direction_label}方向の別ルートを提案しました！` : "✨ ルートを作成しました！");
    } catch (err) {
      showError(err.message || "通信エラーが発生しました");
    } finally {
      setLoading(false);
    }
  }

  function renderRouteResult(route) {
    // 地図描画
    if (routeLayer) map.removeLayer(routeLayer);
    markersLayer.clearLayers();

    const lineColor = route.transport === "drive"
      ? (state.darkTheme ? "#60a5fa" : "#2563eb")
      : (state.darkTheme ? "#fb923c" : "#f97316");

    if (route.geometry && route.geometry.coordinates) {
      routeLayer = L.geoJSON(route.geometry, {
        style: {
          color: lineColor,
          weight: 6,
          opacity: 0.88,
          lineJoin: "round",
          dashArray: route.is_fallback ? "10, 8" : null,
        },
      }).addTo(map);
      map.fitBounds(routeLayer.getBounds(), { padding: [36, 36] });
    }

    // スタート/ゴールピン
    L.marker([route.start.lat, route.start.lon], {
      icon: makeEmojiIcon(route.is_loop ? "🏠" : "🚩", "start"),
    })
      .bindPopup(
        `<strong>${route.is_loop ? "スタート＆ゴール" : "スタート"}</strong><br>${escapeHtml(route.start.label)}`
      )
      .addTo(markersLayer);

    if (!route.is_loop && route.end) {
      L.marker([route.end.lat, route.end.lon], { icon: makeEmojiIcon("🏁", "end") })
        .bindPopup(`<strong>ゴール</strong><br>${escapeHtml(route.end.label)}`)
        .addTo(markersLayer);
    }

    // 寄り道スポットピン
    const stopMarkers = [];
    (route.stops || []).forEach((stop, idx) => {
      const m = L.marker([stop.lat, stop.lon], {
        icon: makeEmojiIcon(stop.icon || "📍", "stop"),
      })
        .bindPopup(
          `<strong>寄り道 ${idx + 1}: ${escapeHtml(stop.name)}</strong><br>` +
          `${escapeHtml(stop.category_label)}（滞在目安 約${stop.stay_min || 5}分）`
        )
        .addTo(markersLayer);
      stopMarkers.push(m);
    });

    // サイドバー結果パネル更新
    $("resultCard").classList.remove("hidden");
    $("resDirectionBadge").textContent = route.is_loop
      ? `${route.direction_label}まわり・${route.transport === "drive" ? "ドライブ" : "散歩"}`
      : `寄り道ルート・${route.transport === "drive" ? "ドライブ" : "散歩"}`;
    $("resTitle").textContent = route.title;

    if (route.until_summary) {
      $("resUntilBanner").textContent = `🕒 ${route.until_summary}`;
      $("resUntilBanner").classList.remove("hidden");
    } else {
      $("resUntilBanner").classList.add("hidden");
    }

    $("resDistance").textContent = `${Number(route.distance_km).toFixed(2)} km`;
    $("resTotalMin").textContent = `${route.total_duration_min} 分`;
    $("resTimeDetail").textContent = route.stay_duration_min > 0
      ? `移動${route.move_duration_min}分 + 寄り道${route.stay_duration_min}分`
      : `移動のみ ${route.move_duration_min}分`;
    $("resEta").textContent = route.eta || "--:--";

    // タグ
    const tagsEl = $("resTags");
    tagsEl.innerHTML = "";
    (route.tags || []).forEach((t) => {
      const span = document.createElement("span");
      span.className = "tag-pill";
      span.textContent = `#${t}`;
      tagsEl.appendChild(span);
    });

    // アドバイス
    const tipsEl = $("resTips");
    if (route.tips && route.tips.length > 0) {
      tipsEl.innerHTML = route.tips.map((t) => `<p>💡 ${escapeHtml(t)}</p>`).join("");
      tipsEl.classList.remove("hidden");
    } else {
      tipsEl.classList.add("hidden");
    }

    // 寄り道リスト
    const stopsList = $("resStopsList");
    stopsList.innerHTML = "";
    if (!route.stops || route.stops.length === 0) {
      stopsList.innerHTML = `<li class="stop-item"><span>寄り道スポット指定なし（おまかせ周回コース）</span></li>`;
    } else {
      route.stops.forEach((s, idx) => {
        const li = document.createElement("li");
        li.className = "stop-item";
        li.innerHTML = `
          <span>${s.icon || "📍"} <strong>${escapeHtml(s.name)}</strong> <small>(${escapeHtml(s.category_label)})</small></span>
          <span class="sub-hint">約${s.stay_min || 5}分</span>
        `;
        li.addEventListener("click", () => {
          map.setView([s.lat, s.lon], 17);
          if (stopMarkers[idx]) stopMarkers[idx].openPopup();
        });
        stopsList.appendChild(li);
      });
    }

    // Googleマップリンク
    $("btnGoogleMaps").href = route.google_maps_url || "#";

    // ステップ道案内
    const steps = route.instructions || [];
    $("stepsCount").textContent = String(steps.length);
    const stepsList = $("resStepsList");
    stepsList.innerHTML = "";
    steps.forEach((st) => {
      const li = document.createElement("li");
      li.textContent = st.text;
      if (st.lat && st.lon) {
        li.addEventListener("click", () => {
          map.setView([st.lat, st.lon], 17);
        });
      }
      stepsList.appendChild(li);
    });
  }

  /* ==================== お気に入り機能（localStorage + Server SQLite 両対応） ==================== */
  function loadLocalFavorites() {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.FAVORITES);
      return raw ? JSON.parse(raw) : [];
    } catch (_) {
      return [];
    }
  }

  function saveLocalFavorites(list) {
    localStorage.setItem(STORAGE_KEYS.FAVORITES, JSON.stringify(list));
  }

  async function syncFavorites() {
    const localFavs = loadLocalFavorites();
    let serverFavs = [];
    try {
      const res = await fetch("/api/favorites");
      if (res.ok) {
        const data = await res.json();
        serverFavs = data.favorites || [];
      }
    } catch (_) {}

    // サーバーとローカルをマージ（created_at + name で重複除去）
    const mergedMap = new Map();
    [...serverFavs, ...localFavs].forEach((f) => {
      const key = f.local_uid || `${f.name}_${f.created_at}`;
      if (!mergedMap.has(key)) mergedMap.set(key, f);
    });
    state.favorites = Array.from(mergedMap.values());
    saveLocalFavorites(state.favorites);
    updateFavBadge();
  }

  function updateFavBadge() {
    $("favCountBadge").textContent = String(state.favorites.length);
  }

  function openSaveFavModal() {
    if (!state.currentRoute) return;
    $("favNameInput").value = state.currentRoute.title || "お気に入りルート";
    $("favMemoInput").value = "";
    $("saveFavModal").classList.remove("hidden");
  }

  async function confirmSaveFavorite() {
    if (!state.currentRoute) return;
    const name = $("favNameInput").value.trim() || state.currentRoute.title;
    const memo = $("favMemoInput").value.trim();
    const r = state.currentRoute;

    const payload = {
      name,
      memo,
      transport: r.transport,
      distance_km: r.distance_km,
      duration_min: r.total_duration_min,
      start_label: r.start?.label || "",
      end_label: r.end?.label || "",
      is_loop: r.is_loop,
      tags: r.tags || [],
      route_data: r,
    };

    let savedObj = {
      ...payload,
      id: null,
      local_uid: `loc_${Date.now()}`,
      created_at: new Date().toLocaleString("ja-JP"),
    };

    try {
      const res = await fetch("/api/favorites", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        const data = await res.json();
        savedObj = { ...data.favorite, local_uid: savedObj.local_uid };
      }
    } catch (_) {}

    state.favorites.unshift(savedObj);
    saveLocalFavorites(state.favorites);
    updateFavBadge();
    $("saveFavModal").classList.add("hidden");
    showToast("⭐ お気に入りルートを登録しました！");
  }

  function renderFavoritesModal() {
    const container = $("favListContainer");
    container.innerHTML = "";
    if (state.favorites.length === 0) {
      container.innerHTML = `<p class="sub-hint">まだお気に入りルートがありません。気に入ったルートを作成して「⭐ お気に入り登録」を押してみましょう！</p>`;
      return;
    }

    state.favorites.forEach((fav, idx) => {
      const div = document.createElement("div");
      div.className = "fav-item";
      const modeIcon = fav.transport === "drive" ? "🚗 ドライブ" : "🚶 散歩";
      div.innerHTML = `
        <div class="fav-item-head">
          <span class="fav-item-title">${escapeHtml(fav.name)}</span>
          <span class="sub-hint">${escapeHtml(fav.created_at || "")}</span>
        </div>
        <div class="fav-item-meta">
          ${modeIcon} / ${Number(fav.distance_km).toFixed(2)} km / 約${fav.duration_min}分
          ${fav.start_label ? ` / ${escapeHtml(fav.start_label)}` : ""}
        </div>
        ${fav.memo ? `<div class="fav-item-memo">📝 ${escapeHtml(fav.memo)}</div>` : ""}
        <div class="fav-item-actions">
          <button type="button" class="btn-chip btn-load-fav">🗺️ 地図に表示</button>
          ${fav.route_data?.google_maps_url ? `<a class="btn-chip" href="${fav.route_data.google_maps_url}" target="_blank" rel="noopener noreferrer">🧭 Googleマップ</a>` : ""}
          <button type="button" class="btn-danger-sm btn-del-fav">削除</button>
        </div>
      `;

      div.querySelector(".btn-load-fav").addEventListener("click", () => {
        if (fav.route_data) {
          state.currentRoute = fav.route_data;
          renderRouteResult(fav.route_data);
          $("favListModal").classList.add("hidden");
          showToast(`「${fav.name}」を表示しました`);
        }
      });

      div.querySelector(".btn-del-fav").addEventListener("click", async () => {
        if (fav.id) {
          try {
            await fetch(`/api/favorites/${fav.id}`, { method: "DELETE" });
          } catch (_) {}
        }
        state.favorites.splice(idx, 1);
        saveLocalFavorites(state.favorites);
        updateFavBadge();
        renderFavoritesModal();
        showToast("お気に入りを削除しました");
      });

      container.appendChild(div);
    });
  }

  function exportFavoritesJson() {
    const blob = new Blob([JSON.stringify(state.favorites, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "furatto_favorites.json";
    a.click();
    URL.revokeObjectURL(url);
  }

  function importFavoritesJson(file) {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result));
        if (!Array.isArray(parsed)) throw new Error("形式が不正です");
        state.favorites = [...parsed, ...state.favorites];
        saveLocalFavorites(state.favorites);
        updateFavBadge();
        renderFavoritesModal();
        showToast(`${parsed.length}件のお気に入りを読み込みました`);
      } catch (e) {
        showToast("JSONファイルの読み込みに失敗しました");
      }
    };
    reader.readAsText(file);
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /* ==================== イベント登録 ==================== */
  function bindEvents() {
    // 移動手段
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.transport = btn.dataset.transport;
        renderDistancePresets();
      });
    });

    // 周回切替
    $("chkLoop").addEventListener("change", (e) => {
      state.isLoop = e.target.checked;
      $("endPointBlock").classList.toggle("hidden", state.isLoop);
      renderBaseMarkers();
    });

    // 地点検索
    $("btnSearchStart").addEventListener("click", () => searchLocation($("startInput").value, "start"));
    $("startInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") searchLocation($("startInput").value, "start");
    });
    $("btnSearchEnd").addEventListener("click", () => searchLocation($("endInput").value, "end"));
    $("endInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") searchLocation($("endInput").value, "end");
    });

    // GPS・自宅登録・地図指定
    $("btnUseGps").addEventListener("click", () => locateUser(true));
    $("btnTrackMe").addEventListener("click", () => locateUser(false));
    $("btnSaveHome").addEventListener("click", () => {
      if (!state.start) {
        showToast("先にスタート地点を設定してください");
        return;
      }
      localStorage.setItem(STORAGE_KEYS.HOME, JSON.stringify(state.start));
      showToast(`🏠「${state.start.label}」を自宅として記憶しました`);
    });
    $("btnLoadHome").addEventListener("click", () => {
      const raw = localStorage.getItem(STORAGE_KEYS.HOME);
      if (!raw) {
        showToast("まだ自宅が登録されていません。「💾 ここを自宅登録」で保存できます");
        return;
      }
      const home = JSON.parse(raw);
      setStartPoint(home);
      showToast("🏠 登録した自宅をセットしました");
    });
    $("btnPickStartOnMap").addEventListener("click", () => enterMapPickMode("start"));
    $("btnPickEndOnMap").addEventListener("click", () => enterMapPickMode("end"));
    $("btnCancelMapPick").addEventListener("click", exitMapPickMode);

    // モードタブ
    document.querySelectorAll(".mode-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        document.querySelectorAll(".mode-tab").forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        state.mode = tab.dataset.mode;
        $("panelDistance").classList.toggle("hidden", state.mode !== "distance");
        $("panelDuration").classList.toggle("hidden", state.mode !== "duration");
        $("panelUntilTime").classList.toggle("hidden", state.mode !== "until_time");
        if (state.mode === "until_time") updateUntilPreview();
      });
    });

    // 距離スライダー・入力同期
    $("distanceSlider").addEventListener("input", (e) => {
      $("distanceInput").value = e.target.value;
      renderDistancePresets();
    });
    $("distanceInput").addEventListener("input", (e) => {
      $("distanceSlider").value = e.target.value;
      renderDistancePresets();
    });

    // 時間プリセット・スライダー
    document.querySelectorAll("[data-dur]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-dur]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        $("durationInput").value = btn.dataset.dur;
        $("durationSlider").value = btn.dataset.dur;
      });
    });
    $("durationSlider").addEventListener("input", (e) => {
      $("durationInput").value = e.target.value;
    });
    $("durationInput").addEventListener("input", (e) => {
      $("durationSlider").value = e.target.value;
    });

    // 次の予定まで時刻
    $("untilTimeInput").addEventListener("change", updateUntilPreview);
    $("bufferSelect").addEventListener("change", updateUntilPreview);

    // 道路条件チップ
    $("optMajorRoads").addEventListener("click", () => {
      state.preferMajorRoads = !state.preferMajorRoads;
      if (state.preferMajorRoads) {
        state.quietStreets = false;
        $("optQuietStreets").classList.remove("active");
      }
      $("optMajorRoads").classList.toggle("active", state.preferMajorRoads);
    });
    $("optBrightNight").addEventListener("click", () => {
      state.brightNight = !state.brightNight;
      if (state.brightNight) {
        state.quietStreets = false;
        $("optQuietStreets").classList.remove("active");
        applyTheme(true);
      }
      $("optBrightNight").classList.toggle("active", state.brightNight);
    });
    $("optQuietStreets").addEventListener("click", () => {
      state.quietStreets = !state.quietStreets;
      if (state.quietStreets) {
        state.preferMajorRoads = false;
        state.brightNight = false;
        $("optMajorRoads").classList.remove("active");
        $("optBrightNight").classList.remove("active");
      }
      $("optQuietStreets").classList.toggle("active", state.quietStreets);
    });

    // POIカテゴリチップ
    document.querySelectorAll(".poi-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const cat = chip.dataset.cat;
        if (state.categories.has(cat)) {
          state.categories.delete(cat);
          chip.classList.remove("active");
        } else {
          state.categories.add(cat);
          chip.classList.add("active");
        }
      });
    });

    // ルート生成・再抽選
    $("btnGenerate").addEventListener("click", () => generateRoute(false));
    $("btnReroll").addEventListener("click", () => generateRoute(true));

    // テーマ切替
    $("btnThemeToggle").addEventListener("click", () => applyTheme(!state.darkTheme));

    // パンダロゴクリックでころころジャンプ
    const pandaBtn = $("pandaLogoBtn");
    if (pandaBtn) {
      const pandaMsgs = [
        "🐼 ころころ〜！今日はどこ歩こう？",
        "🐼 おなかすいたらコンビニやカフェに寄ろう♪",
        "🐼 次の予定までちょっとだけ寄り道しよ〜！",
        "🐼 ぽよんっ！別ルートボタンで何度でも探せるよ",
      ];
      pandaBtn.addEventListener("click", () => {
        pandaBtn.classList.remove("happy");
        void pandaBtn.offsetWidth;
        pandaBtn.classList.add("happy");
        showToast(pandaMsgs[Math.floor(Math.random() * pandaMsgs.length)]);
      });
    }

    // お気に入りモーダル
    $("btnSaveFavorite").addEventListener("click", openSaveFavModal);
    $("btnConfirmSaveFav").addEventListener("click", confirmSaveFavorite);
    $("btnOpenFavorites").addEventListener("click", () => {
      renderFavoritesModal();
      $("favListModal").classList.remove("hidden");
    });
    $("btnExportFavs").addEventListener("click", exportFavoritesJson);
    $("inputImportFavs").addEventListener("change", (e) => {
      if (e.target.files && e.target.files[0]) {
        importFavoritesJson(e.target.files[0]);
        e.target.value = "";
      }
    });

    // モーダル閉じる
    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => $(btn.dataset.close).classList.add("hidden"));
    });
    document.querySelectorAll(".modal").forEach((modal) => {
      modal.addEventListener("click", (e) => {
        if (e.target === modal) modal.classList.add("hidden");
      });
    });
  }

  function bootstrap() {
    initMap();
    bindEvents();
    renderDistancePresets();
    initUntilTimeDefault();
    checkNightRecommendation();

    // テーマ復元
    const savedTheme = localStorage.getItem(STORAGE_KEYS.THEME);
    if (savedTheme === "dark") applyTheme(true);

    // 自宅復元（未登録なら仮スタート地点をセット）
    const savedHome = localStorage.getItem(STORAGE_KEYS.HOME);
    if (savedHome) {
      try {
        setStartPoint(JSON.parse(savedHome));
      } catch (_) {
        setStartPoint(DEFAULT_POINT);
      }
    } else {
      setStartPoint(DEFAULT_POINT);
    }

    syncFavorites();
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
