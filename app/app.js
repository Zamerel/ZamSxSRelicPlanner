// Browser UI for the relic app: series/element filters, collection tracking,
// screenshot import and the pull advisor. Inlined into the page by build_relics_app.py.
  (function () {
    'use strict';
    const elementIcons = @{ELEMENT_ICONS};
    // All series are embedded; the unlock selector below blocks later ones.
    const relics = JSON.parse(document.getElementById('relic-data').textContent);
    const unlockOrder = @{UNLOCK_ORDER};
    const series = document.getElementById('series');
    const unlockThrough = document.getElementById('unlock-through');
    const unlockNote = document.getElementById('unlock-note');
    const elements = document.getElementById('elements');
    const seriesMode = document.getElementById('series-mode');
    const elementMode = document.getElementById('element-mode');
    const search = document.getElementById('search');
    const list = document.getElementById('list');
    const count = document.getElementById('count');
    const ownedTab = document.getElementById('owned-tab');
    const unownedTab = document.getElementById('unowned-tab');
    const importFile = document.getElementById('import-file');
    const screenshotFile = document.getElementById('screenshot-file');
    const screenshotElement = document.getElementById('screenshot-element');
    const clipboardButton = document.getElementById('clipboard-button');
    const importStatus = document.getElementById('import-status');
    const accountBar = document.getElementById('account-bar');
    const accountStatus = document.getElementById('account-status');
    const loginButton = document.getElementById('login-button');
    const logoutButton = document.getElementById('logout-button');
    const apiOrigin = @{API_ORIGIN};
    const apiUrl = path => `${apiOrigin}${path}`;
    // Cross-site cookies are often blocked, so OAuth also returns the session
    // token in the URL fragment. Keep it for this tab only and send it as a
    // Bearer header alongside the cookie.
    const sessionKey = 'purrwikimania-session-v1';
    const getSessionToken = () => { try { return sessionStorage.getItem(sessionKey); } catch { return null; } };
    const setSessionToken = value => { try { sessionStorage.setItem(sessionKey, value); } catch {} };
    const clearSessionToken = () => { try { sessionStorage.removeItem(sessionKey); } catch {} };
    const authHeaders = headers => {
      const token = getSessionToken();
      return token ? { ...headers, Authorization: `Bearer ${token}` } : headers;
    };
    const hashToken = location.hash.match(/(?:^#|&)relic-session=([^&]+)/);
    if (hashToken) {
      setSessionToken(decodeURIComponent(hashToken[1]));
      history.replaceState(null, '', location.pathname + location.search);
    }
    // Same-origin localhost or a configured public backend can save server-side.
    const localApi = location.protocol === 'http:'
      && (location.hostname === '127.0.0.1' || location.hostname === 'localhost');
    const canUseServer = Boolean(apiOrigin) || localApi;
    // Screenshot recognition always runs on the server: Cloud Run in production,
    // cloud_server.py --dev locally. There is no browser-side fallback.
    let screenshotImport = localApi || Boolean(apiOrigin);
    accountBar.hidden = !canUseServer;
    function updateScreenshotControls() {
      const hint = screenshotImport ? '' : 'Screenshot recognition is unavailable in this build.';
      clipboardButton.disabled = !screenshotImport;
      screenshotFile.disabled = !screenshotImport;
      clipboardButton.title = hint;
      screenshotFile.title = hint;
    }
    updateScreenshotControls();
    const screenshotQueue = document.getElementById('screenshot-queue');
    const importDialog = document.getElementById('import-dialog');
    const importDialogForm = document.getElementById('import-dialog-form');
    const importDialogSummary = document.getElementById('import-dialog-summary');
    const importDialogList = document.getElementById('import-dialog-list');
    const importSlotMap = document.getElementById('import-slot-map');
    const importConfirmCheckWrap = document.getElementById('import-confirm-check-wrap');
    const importConfirmCheck = document.getElementById('import-confirm-check');
    const importConfirmButton = document.getElementById('import-confirm');
    const importCancel = document.getElementById('import-cancel');
    const syncDialog = document.getElementById('sync-dialog');
    const syncDialogSummary = document.getElementById('sync-dialog-summary');
    const syncDialogOptions = document.getElementById('sync-dialog-options');
    const syncUseLocal = document.getElementById('sync-use-local');
    const syncUseServer = document.getElementById('sync-use-server');
    const relicById = new Map(relics.map(r => [String(r.id), r]));
    const esc = value => String(value ?? '').replace(/[&<>'"]/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[char]));
    const errorText = error => {
      if (error instanceof Error) return error.message;
      if (error && typeof error === 'object') {
        if (typeof error.message === 'string') return error.message;
        if (typeof error.error === 'string') return error.error;
        try { return JSON.stringify(error); } catch { return 'Unknown error'; }
      }
      return String(error || 'Unknown error');
    };
    // A failed cross-origin fetch is reported generically by browsers. Cloud Run
    // can also answer 429 without CORS headers, so JS cannot read that body.
    const apiErrorText = error => {
      const text = errorText(error);
      return /NetworkError|Failed to fetch|Load failed|Network request failed/i.test(text)
        ? 'API is busy or temporarily unavailable. Try again in a moment.'
        : text;
    };
    const collectionKey = 'purrwikimania-relic-collection-v1';
    const shardsKey = 'purrwikimania-relic-shards-v1';
    const unlockKey = 'purrwikimania-unlocked-series-v1';
    // Storage can be unavailable (private mode, quota) or contain corrupt JSON;
    // reading must never prevent the page from starting (see app/storage.js).
    const { readStored, readStoredObject, writeStored } = createSafeStorage();
    let owned = normalizeOwned(readStoredObject(collectionKey, {}));
    let shards = normalizeShards(readStoredObject(shardsKey, {}));
    const savedUnlock = readStored(unlockKey);
    let unlockedCount = savedUnlock === null ? unlockOrder.length
      : Math.max(0, Math.min(unlockOrder.length, Math.trunc(Number(savedUnlock) || 0)));
    let unlockedPools = new Set(unlockOrder.slice(0, unlockedCount).map(s => Number(s.id)));
    const isSeriesUnlocked = id => id === 'other' || !id || unlockedPools.has(Number(id));
    let collectionView = 'owned';
    let saveQueue = Promise.resolve();
    // Recognition runs in parallel by default: every queued screenshot is sent
    // to the API immediately, so multiple instances never block each other.
    // A per-screenshot retry queue is used only when a request fails.
    const MAX_RECOGNITION_RETRIES = 3;
    const RETRY_BASE_DELAY_MS = 1000;

    function normalizeOwned(raw) {
      const normalized = {};
      Object.entries(raw || {}).forEach(([id, stars]) => {
        normalized[String(id)] = Math.max(0, Math.min(6, Number(stars) || 0));
      });
      return normalized;
    }
    function normalizeShards(raw) {
      const normalized = {};
      Object.entries(raw || {}).forEach(([id, count]) => {
        const value = Math.max(0, Math.trunc(Number(count) || 0));
        if (value > 0) normalized[String(id)] = value;
      });
      return normalized;
    }
    function ownedCount(data) {
      return Object.keys(data || {}).length;
    }
    function ownedStars(data) {
      return Object.values(data || {}).reduce((sum, stars) => sum + (Number(stars) || 0), 0);
    }
    function shardCount(data) {
      return Object.values(data || {}).reduce((sum, count) => sum + (Number(count) || 0), 0);
    }
    function shardsOf(id) {
      return shards[String(id)] || 0;
    }
    function collectionsEqual(aOwned, bOwned, aUnlocked, bUnlocked, aShards, bShards) {
      if (Number(aUnlocked) !== Number(bUnlocked)) return false;
      const aKeys = Object.keys(aOwned || {});
      const bKeys = Object.keys(bOwned || {});
      if (aKeys.length !== bKeys.length) return false;
      if (!aKeys.every(key => (aOwned[key] || 0) === (bOwned[key] || 0))) return false;
      const aShardKeys = Object.keys(aShards || {});
      const bShardKeys = Object.keys(bShards || {});
      if (aShardKeys.length !== bShardKeys.length) return false;
      return aShardKeys.every(key => (aShards[key] || 0) === (bShards[key] || 0));
    }
    function hasCollectionData(data) {
      return ownedCount(data) > 0;
    }
    function formatSyncDate(value) {
      if (!value) return 'Date unavailable';
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return 'Date unavailable';
      return date.toLocaleString();
    }
    function normalizeUnlocked(raw) {
      return Math.max(0, Math.min(unlockOrder.length, Math.trunc(Number(raw) || 0)));
    }
    function readLocalCollectionSnapshot() {
      let localOwned = {};
      let localShards = {};
      let localUnlocked = unlockOrder.length;
      localOwned = normalizeOwned(readStoredObject(collectionKey, {}));
      localShards = normalizeShards(readStoredObject(shardsKey, {}));
      const saved = readStored(unlockKey);
      localUnlocked = saved === null ? unlockOrder.length : normalizeUnlocked(saved);
      return { owned: localOwned, shards: localShards, unlocked: localUnlocked };
    }
    function syncOptionHtml(title, meta, details) {
      return `
        <section class="sync-option">
          <h3>${esc(title)}</h3>
          <p class="sync-meta">${esc(meta)}</p>
          ${details.map(line => `<p>${esc(line)}</p>`).join('')}
        </section>`;
    }
    function chooseCollectionSource(localSnapshot, serverSnapshot) {
      const localMeta = `${ownedCount(localSnapshot.owned)} relics, ${ownedStars(localSnapshot.owned)} stars, ${shardCount(localSnapshot.shards)} shards`;
      const serverMeta = `${ownedCount(serverSnapshot.owned)} relics, ${ownedStars(serverSnapshot.owned)} stars, ${shardCount(serverSnapshot.shards)} shards`;
      const localDetails = [
        `Unlocked series: ${localSnapshot.unlocked}/${unlockOrder.length}`,
        'Saved in this browser (local date unavailable).',
      ];
      const serverDetails = [
        `Unlocked series: ${serverSnapshot.unlocked}/${unlockOrder.length}`,
        `Last saved on server: ${formatSyncDate(serverSnapshot.updated_at)}`,
      ];
      syncDialogSummary.textContent = 'Both this browser and your Discord account have saved collection data. Choose which version to keep. The selected version will be used now and saved.';
      syncDialogOptions.innerHTML = syncOptionHtml('Browser data', localMeta, localDetails) + syncOptionHtml('Discord account data', serverMeta, serverDetails);
      syncDialog.showModal();
      return new Promise(resolve => {
        let settled = false;
        const finish = choice => {
          if (settled) return;
          settled = true;
          syncUseLocal.removeEventListener('click', onLocal);
          syncUseServer.removeEventListener('click', onServer);
          syncDialog.removeEventListener('cancel', onCancel);
          resolve(choice);
        };
        const onLocal = () => { syncDialog.close(); finish('local'); };
        const onServer = () => { syncDialog.close(); finish('server'); };
        const onCancel = event => { event.preventDefault(); };
        syncUseLocal.addEventListener('click', onLocal);
        syncUseServer.addEventListener('click', onServer);
        syncDialog.addEventListener('cancel', onCancel);
      });
    }
    let authenticated = false;
    let serverSync = localApi;

    function applyUnlockedCount(value) {
      unlockedCount = Math.max(0, Math.min(unlockOrder.length, Math.trunc(Number(value) || 0)));
      writeStored(unlockKey, String(unlockedCount));
      updateUnlocked();
    }
    function persistToFile() {
      if (!serverSync) return Promise.resolve(false);
      const snapshot = { ...owned };
      const shardSnapshot = { ...shards };
      const unlocked = unlockedCount;
      saveQueue = saveQueue
        .catch(() => {})
        .then(async () => {
          const response = await fetch(apiUrl('/api/collection'), {
            method: 'POST',
            credentials: 'include',
            headers: authHeaders({ 'Content-Type': 'application/json', 'X-Requested-With': 'RelicApp' }),
            body: JSON.stringify({ owned: snapshot, shards: shardSnapshot, unlocked }),
          });
          if (!response.ok) throw new Error('Failed to save collection');
          return true;
        });
      return saveQueue;
    }
    function saveCollection() {
      writeStored(collectionKey, JSON.stringify(owned));
      writeStored(shardsKey, JSON.stringify(shards));
      persistToFile().catch(error => {
        importStatus.textContent = `Failed to save to server: ${errorText(error)}`;
      });
    }
    function setOwned(id, stars = 0, persist = true) {
      owned[String(id)] = Math.max(0, Math.min(6, Number(stars) || 0));
      if (persist) saveCollection();
    }
    function setShards(id, count, persist = true) {
      const value = Math.max(0, Math.trunc(Number(count) || 0));
      if (value > 0) shards[String(id)] = value;
      else delete shards[String(id)];
      if (persist) saveCollection();
    }

    async function loadCollection() {
      if (!serverSync) {
        importStatus.textContent = localApi
          ? 'Local mode: saving in this browser only.'
          : 'Guest mode: collection is stored in this browser only. Sign in with Discord to sync it to the server.';
        return;
      }
      try {
        const response = await fetch(apiUrl('/api/collection'), {
          credentials: 'include',
          cache: 'no-store',
          headers: authHeaders({}),
        });
        if (!response.ok) throw new Error('Failed to read collection');
        const data = await response.json();
        const account = data.scope === 'account';
        const serverOwned = normalizeOwned(data.owned);
        const serverShards = normalizeShards(data.shards);
        const serverUnlocked = normalizeUnlocked(data.unlocked);
        if (account && data.exists) {
          const local = readLocalCollectionSnapshot();
          const localHasData = hasCollectionData(local.owned) || shardCount(local.shards) > 0;
          const different = !collectionsEqual(local.owned, serverOwned, local.unlocked, serverUnlocked, local.shards, serverShards);
          if (localHasData && different) {
            const choice = await chooseCollectionSource(local, { owned: serverOwned, shards: serverShards, unlocked: serverUnlocked, updated_at: data.updated_at });
            if (choice === 'local') {
              owned = normalizeOwned(local.owned);
              shards = normalizeShards(local.shards);
              applyUnlockedCount(local.unlocked);
              writeStored(collectionKey, JSON.stringify(owned));
              writeStored(shardsKey, JSON.stringify(shards));
              render();
              const ok = await persistToFile();
              importStatus.textContent = ok
                ? `Using browser data: ${ownedCount(owned)} relics, ${ownedStars(owned)} stars, ${shardCount(shards)} shards. Saved to your Discord account.`
                : `Using browser data: ${ownedCount(owned)} relics, ${ownedStars(owned)} stars, ${shardCount(shards)} shards. Failed to save to server.`;
              return;
            }
          }
          owned = serverOwned;
          shards = serverShards;
          writeStored(collectionKey, JSON.stringify(owned));
          writeStored(shardsKey, JSON.stringify(shards));
          applyUnlockedCount(serverUnlocked);
          render();
          importStatus.textContent = `Loaded ${ownedCount(owned)} relics and ${shardCount(shards)} shards from your Discord account (${formatSyncDate(data.updated_at)}).`;
          return;
        }
        if (data.exists) {
          owned = serverOwned;
          shards = serverShards;
          writeStored(collectionKey, JSON.stringify(owned));
          writeStored(shardsKey, JSON.stringify(shards));
          if (data.unlocked !== undefined && data.unlocked !== null) applyUnlockedCount(serverUnlocked);
          render();
          importStatus.textContent = `Loaded collection from outputs/${data.file}.`;
        } else {
          await persistToFile();
          importStatus.textContent = account
            ? 'Created server collection for your Discord account.'
            : `Created collection file outputs/${data.file}.`;
        }
      } catch (error) {
        importStatus.textContent = `Failed to load collection: ${errorText(error)}`;
      }
    }
    async function updateAccountUI() {
      if (!canUseServer) return;
      try {
        const response = await fetch(apiUrl('/api/auth/me'), {
          credentials: 'include',
          cache: 'no-store',
          headers: authHeaders({}),
        });
        if (!response.ok) throw new Error('auth unavailable');
        const data = await response.json();
        authenticated = Boolean(data.authenticated && data.user);
        if (!authenticated && getSessionToken()) clearSessionToken();
        serverSync = localApi || authenticated;
        screenshotImport = localApi || Boolean(apiOrigin);
        updateScreenshotControls();
        if (authenticated) {
          accountStatus.textContent = `Signed in as ${data.user.display_name || data.user.username}`;
          loginButton.hidden = true;
          logoutButton.hidden = false;
        } else {
          accountStatus.textContent = localApi ? 'Guest — saving locally' : 'Guest — saving in this browser';
          loginButton.hidden = data.auth_enabled === false;
          logoutButton.hidden = true;
        }
      } catch {
        authenticated = false;
        serverSync = localApi;
        screenshotImport = localApi || Boolean(apiOrigin);
        updateScreenshotControls();
        accountStatus.textContent = 'Server sync unavailable';
        loginButton.hidden = true;
        logoutButton.hidden = true;
      }
    }
    loginButton.addEventListener('click', () => {
      window.location.assign(apiUrl('/api/auth/login?next=' + encodeURIComponent(location.href)));
    });
    logoutButton.addEventListener('click', async () => {
      try {
        const response = await fetch(apiUrl('/api/auth/logout'), {
          method: 'POST',
          credentials: 'include',
          headers: authHeaders({ 'X-Requested-With': 'RelicApp' }),
        });
        if (!response.ok) throw new Error('Failed to sign out');
        clearSessionToken();
        authenticated = false;
        serverSync = localApi;
        screenshotImport = localApi || Boolean(apiOrigin);
        updateScreenshotControls();
        importStatus.textContent = 'Signed out. Collection stays in this browser.';
        await updateAccountUI();
      } catch (error) {
        importStatus.textContent = `Failed to sign out: ${errorText(error)}`;
      }
    });
    function setCollectionView(view) {
      collectionView = view;
      ownedTab.setAttribute('aria-pressed', String(view === 'owned'));
      unownedTab.setAttribute('aria-pressed', String(view === 'unowned'));
      render();
    }

    const unlockIndex = new Map(unlockOrder.map((s, i) => [String(s.id), i]));
    const seriesItems = [...new Map(relics.filter(r => r.pool_id).map(r => [r.pool_id, r])).values()]
      .sort((a, b) => (unlockIndex.get(String(a.pool_id)) ?? unlockOrder.length)
        - (unlockIndex.get(String(b.pool_id)) ?? unlockOrder.length)
        || Number(a.pool_id) - Number(b.pool_id));
    seriesItems.push({ pool_id: 'other', map_name: 'Other', pool_name: 'No series' });
    let chosenSeries = String(seriesItems[0].pool_id);
    unlockThrough.innerHTML = [
      '<option value="0">None (all series blocked)</option>',
      ...unlockOrder.map((s, i) => `<option value="${i + 1}">${esc(s.stage)} — ${esc(s.map)} — ${esc(s.name)}</option>`),
    ].join('');
    function updateUnlocked() {
      unlockedPools = new Set(unlockOrder.slice(0, unlockedCount).map(s => Number(s.id)));
      unlockThrough.value = String(unlockedCount);
      const last = unlockOrder[unlockedCount - 1];
      unlockNote.textContent = !last ? 'All pullable series are blocked.'
        : `Unlocked through ${last.stage} — ${last.map} — ${last.name} (${unlockedCount} of ${unlockOrder.length} series).`;
      if (!isSeriesUnlocked(chosenSeries)) {
        chosenSeries = String(seriesItems.find(item => isSeriesUnlocked(item.pool_id)).pool_id);
      }
      renderSeries();
    }
    unlockThrough.addEventListener('change', () => {
      applyUnlockedCount(unlockThrough.value);
      saveCollection();
      render();
    });
    updateUnlocked();
    let chosenElement = 'Light';
    let filterMode = 'element';
    screenshotElement.value = chosenElement;
    function renderElementIcons() {
      elements.querySelectorAll('[data-element]').forEach(item => {
        const active = item.getAttribute('aria-pressed') === 'true';
        item.querySelector('img').src = elementIcons[`${item.dataset.element.toLowerCase()}-${active ? 'active' : 'inactive'}`];
      });
    }
    renderElementIcons();
    function renderSeries() {
      series.innerHTML = seriesItems.map(item => {
        const locked = !isSeriesUnlocked(item.pool_id);
        return `
      <button class="series-button" type="button" data-series="${esc(item.pool_id)}" data-locked="${locked}" aria-pressed="${String(item.pool_id) === chosenSeries}"${locked ? ' aria-disabled="true" title="Locked ? raise &quot;Unlocked through&quot; to select this series"' : ''}>
        <span class="series-map">${locked ? '<span aria-hidden="true">🔒 </span>' : ''}${esc(item.map_name)}</span>
        <span class="series-name">${esc(item.pool_name)}${locked ? ' <span class="series-lock-label">(locked)</span>' : ''}</span>
      </button>`;
      }).join('');
    }

    const qualityOrder = ['Gold', 'Orange', 'Purple', 'Blue'];
    const qualityNames = { Gold: 'Mythic', Orange: 'Legendary', Purple: 'Epic', Blue: 'Rare' };
    const qualityLabel = quality => qualityNames[quality] || quality;

    function renderCard(r) {
      const stars = owned[r.id] ?? 0;
      const statsText = r.calculated_stats_by_star?.[String(stars)] ?? r.calculated_stats;
      const shardTotal = shardsOf(r.id);
      return `
        <article class="q-${esc(r.quality)}">
          <div class="card-banner"><h2>${esc(r.name)}</h2>${statsText ? `<div class="stats">${esc(statsText)}</div>` : ''}</div>
          <div class="card-content">
            <p class="kind">Relic</p>
            <img class="relic-image" src="${esc(r.image_url)}" alt="${esc(r.name)}" loading="lazy">
            <dl>
            <div class="row"><dt>Quality</dt><dd>${esc(qualityLabel(r.quality))}</dd></div>
            <div class="row"><dt>Element</dt><dd>${esc(r.element)}</dd></div>
            <div class="row"><dt>Set</dt><dd>${esc(r.set_name || '—')}</dd></div>
            <div class="row"><dt>Series</dt><dd>${esc(r.pool_name || '—')}</dd></div>
            <div class="row"><dt>Map</dt><dd>${esc(r.map_name || '—')}</dd></div>
            ${r.region_name ? `<div class="row"><dt>Region</dt><dd>${esc(r.region_name)}</dd></div>` : ''}
            ${shardTotal && !Object.hasOwn(owned, r.id) ? `<div class="row"><dt>Shards</dt><dd>${shardTotal}</dd></div>` : ''}
            </dl>
            <div class="stars" aria-label="${owned[r.id] || 0} of 6 stars">${owned[r.id] === 6 ? '✦' : `${'★'.repeat(owned[r.id] || 0)}${'☆'.repeat(5 - (owned[r.id] || 0))}`}</div>
            <div class="card-actions">
              ${Object.hasOwn(owned, r.id)
                ? `<button class="star-control" data-action="decrease" data-id="${r.id}" aria-label="Decrease star">−</button><span class="star-number">${owned[r.id]}</span><button class="star-control" data-action="increase" data-id="${r.id}" aria-label="Increase star">+</button><button class="card-action" data-action="remove" data-id="${r.id}">Remove</button>`
                : `<button class="card-action add" data-action="add" data-id="${r.id}">Add</button>`}
            </div>
            ${Object.hasOwn(owned, r.id) ? `<label class="shard-control">Shards <input type="number" min="0" step="1" value="${shardTotal}" data-shard-id="${r.id}" aria-label="Shard count for ${esc(r.name)}"></label>` : ''}
          </div>
        </article>`;
    }

    function render() {
      const term = search.value.trim().toLocaleLowerCase();
      const filtered = relics.filter(r =>
        isSeriesUnlocked(r.pool_id) &&
        (term || (filterMode === 'series'
          ? (chosenSeries === 'other' ? !r.pool_id : String(r.pool_id) === chosenSeries)
          : r.element === chosenElement)) &&
        (collectionView === 'owned' ? Object.hasOwn(owned, r.id) : !Object.hasOwn(owned, r.id)) &&
        (!term || `${r.name} ${r.set_name} ${r.element} ${qualityLabel(r.quality)} ${r.map_name || ''} ${r.region_name || ''}`.toLocaleLowerCase().includes(term))
      );
      const ownedCount = relics.filter(r => Object.hasOwn(owned, r.id)).length;
      ownedTab.textContent = `Owned (${ownedCount})`;
      unownedTab.textContent = `Unowned (${relics.length - ownedCount})`;
      count.textContent = term
        ? `${filtered.length} relics in this view (search ignores series/element filter) · ${shardCount(shards)} shards owned`
        : `${filtered.length} relics in this view · ${shardCount(shards)} shards owned`;
      const qualities = [...qualityOrder, ...new Set(filtered.map(r => r.quality).filter(q => !qualityOrder.includes(q)))];
      list.innerHTML = qualities
        .map(quality => ({ quality, items: filtered.filter(r => r.quality === quality) }))
        .filter(section => section.items.length > 0)
        .map(section => `
          <section class="quality-section q-${esc(section.quality)}">
            <h3 class="quality-heading">${esc(qualityLabel(section.quality))} <span>(${section.items.length})</span></h3>
            <div class="quality-grid">${section.items.map(renderCard).join('')}</div>
          </section>`).join('');
      renderAdvisor();
    }
    function selectSeries(id) {
      if (!isSeriesUnlocked(id)) return;
      chosenSeries = String(id);
      let chosen = null;
      series.querySelectorAll('[data-series]').forEach(item => {
        const active = item.dataset.series === chosenSeries;
        if (active) chosen = item;
        item.setAttribute('aria-pressed', String(active));
      });
      chosen?.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' });
      render();
    }
    series.addEventListener('click', event => {
      const button = event.target.closest('[data-series]');
      if (button) selectSeries(button.dataset.series);
    });
    list.addEventListener('click', event => {
      const button = event.target.closest('[data-action]');
      if (!button) return;
      const id = button.dataset.id;
      const action = button.dataset.action;
      if (action === 'add') setOwned(id, 0);
      if (action === 'remove') { delete owned[id]; saveCollection(); }
      if (action === 'increase') setOwned(id, Math.min(6, (owned[id] || 0) + 1));
      if (action === 'decrease') setOwned(id, Math.max(0, (owned[id] || 0) - 1));
      render();
    });
    list.addEventListener('change', event => {
      const input = event.target.closest('[data-shard-id]');
      if (!input) return;
      setShards(input.dataset.shardId, Math.max(0, Math.trunc(Number(input.value) || 0)));
      render();
    });
    elements.addEventListener('click', event => {
      const button = event.target.closest('[data-element]');
      if (!button) return;
      chosenElement = button.dataset.element;
      screenshotElement.value = chosenElement;
      elements.querySelectorAll('[data-element]').forEach(item => {
        const active = item === button;
        item.setAttribute('aria-pressed', String(active));
        item.querySelector('img').src = elementIcons[`${item.dataset.element.toLowerCase()}-${active ? 'active' : 'inactive'}`];
      });
      render();
    });
    function setFilterMode(mode) {
      filterMode = mode;
      series.hidden = mode !== 'series';
      elements.hidden = mode !== 'element';
      seriesMode.setAttribute('aria-pressed', String(mode === 'series'));
      elementMode.setAttribute('aria-pressed', String(mode === 'element'));
      render();
    }
    seriesMode.addEventListener('click', () => setFilterMode('series'));
    elementMode.addEventListener('click', () => setFilterMode('element'));
    ownedTab.addEventListener('click', () => setCollectionView('owned'));
    unownedTab.addEventListener('click', () => setCollectionView('unowned'));
    let pendingImport = [];
    let pendingSlotLayout = [];
    let pendingSlotRecords = [];
    let pendingWarnings = [];
    let nextQueueId = 1;
    const queuedScreenshots = [];
    const screenshotElements = ['Light', 'Dark', 'Wind', 'Water', 'Fire'];

    function starChange(id, proposedStars) {
      if (!Object.hasOwn(owned, id)) return { kind: 'new', text: `New (${proposedStars}★)` };
      const current = owned[id] || 0;
      if (current === proposedStars) return { kind: 'same', text: `Owned: ${current}★` };
      return { kind: 'update', text: `Stars: ${current}★ → ${proposedStars}★` };
    }
    function shardChange(id, proposedShards) {
      const current = shardsOf(id);
      if (current === proposedShards) return { kind: 'same', text: `Shards: ${current}` };
      return { kind: 'update', text: `Shards: ${current} → ${proposedShards}` };
    }
    function describeChange(id, proposedStars, proposedShards) {
      const parts = [];
      let kind = 'same';
      if (proposedStars !== null && proposedStars !== undefined) {
        const change = starChange(id, proposedStars);
        parts.push(change.text);
        if (change.kind !== 'same') kind = change.kind;
      }
      if (proposedShards !== null && proposedShards !== undefined) {
        const change = shardChange(id, proposedShards);
        parts.push(change.text);
        if (change.kind !== 'same') kind = change.kind;
      }
      return { kind, text: parts.join(' · ') || 'No change' };
    }

    function buildPendingImport(items, slotRecords) {
      return (items || [])
        .map((item, idx) => {
          const id = String(item.id);
          const relic = relicById.get(id);
          if (!relic) return null;
          const rawStars = item.stars !== undefined && item.stars !== null ? item.stars : item.star;
          const hasStars = rawStars !== undefined && rawStars !== null;
          const stars = hasStars ? Math.max(0, Math.min(6, Number(rawStars) || 0)) : null;
          const hasShards = item.shards !== undefined && item.shards !== null;
          const proposedShards = hasShards ? Math.max(0, Math.trunc(Number(item.shards) || 0)) : null;
          const change = describeChange(id, stars, proposedShards);
          const quality = item.detected_quality || relic.quality;
          const altMap = new Map();
          (item.alternatives || []).forEach(alt => {
            const altRelic = relicById.get(String(alt.id));
            if (altRelic) altMap.set(String(altRelic.id), { relic: altRelic, confidence: alt.confidence });
          });
          if (!altMap.has(id)) altMap.set(id, { relic, confidence: item.confidence });
          relics
            .filter(r => r.element === relic.element && r.quality === quality && !altMap.has(String(r.id)))
            .forEach(r => altMap.set(String(r.id), { relic: r, confidence: null }));
          const slotRecord = (slotRecords || []).find(row => Number(row.slot) === Number(item.slot));
          return {
            index: idx,
            id,
            slot: item.slot,
            stars,
            shards: proposedShards,
            confidence: item.confidence,
            quality,
            checked: change.kind !== 'same',
            starReliable: slotRecord ? slotRecord.star_reliable !== false : true,
            options: [...altMap.values()],
          };
        })
        .filter(Boolean);
    }

    function renderSlotMapHtml(slotLayout, slotRecords) {
      if (!slotLayout || !slotLayout.length) return '';
      const recordBySlot = new Map((slotRecords || []).map(row => [Number(row.slot), row]));
      return slotLayout.map(row => `
        <div class="slot-map-row">
          ${row.map(slot => {
            const record = recordBySlot.get(Number(slot));
            const status = record && record.empty
              ? 'empty'
              : (record && record.star_reliable === false ? 'unreliable' : (record && record.recognized === false ? 'unmatched' : 'recognized'));
            const label = record && record.empty ? '∅' : String(slot);
            const title = record
              ? (record.empty ? `Slot ${slot}: empty` : `Slot ${slot}: ${record.name || 'unmatched'}${typeof record.confidence === 'number' ? ` (${record.confidence}%)` : ''}`)
              : `Slot ${slot}`;
            return `<div class="slot-cell ${status}" title="${esc(title)}">${esc(label)}</div>`;
          }).join('')}
        </div>`).join('');
    }

    function renderSlotMap() {
      const html = renderSlotMapHtml(pendingSlotLayout, pendingSlotRecords);
      importSlotMap.innerHTML = html;
      importSlotMap.hidden = !html;
    }

    function renderPreviewRowsHtml(rows) {
      return rows.map((row, idx) => {
        const relic = relicById.get(row.id);
        const change = describeChange(row.id, row.stars, row.shards);
        const confText = typeof row.confidence === 'number' ? `Confidence: ${row.confidence}%` : (row.confidence ? String(row.confidence) : '');
        const optionsHtml = row.options.map(opt => {
          const optId = String(opt.relic.id);
          const optConf = typeof opt.confidence === 'number' ? ` (${opt.confidence}%)` : '';
          return `<option value="${esc(optId)}" ${optId === row.id ? 'selected' : ''}>${esc(opt.relic.name)}${esc(optConf)}</option>`;
        }).join('');
        const starsHtml = row.stars === null ? '' : `
          <select class="preview-stars" data-preview-stars="${idx}" aria-label="Star count">${
            [0, 1, 2, 3, 4, 5, 6].map(value =>
              `<option value="${value}" ${value === row.stars ? 'selected' : ''}>${value === 6 ? '6 (✦)' : `${value} ★`}</option>`
            ).join('')
          }</select>`;
        const shardsHtml = row.shards === null ? '' : `
          <label class="preview-shards">Shards
            <input type="number" min="0" step="1" value="${row.shards}" data-preview-shards="${idx}" aria-label="Shard count">
          </label>`;
        return `
          <div class="preview-row q-${esc(relic.quality)}" data-preview-index="${idx}">
            <input type="checkbox" data-preview-check="${idx}" ${row.checked ? 'checked' : ''} aria-label="Apply change for ${esc(relic.name)}">
            <img src="${esc(relic.image_url)}" alt="${esc(relic.name)}">
            <div class="preview-info">
              <select class="preview-select" data-preview-relic="${idx}" aria-label="Select relic">${optionsHtml}</select>
              <div class="preview-meta">
                <span class="preview-badge">${esc(qualityLabel(relic.quality))}</span>
                <span class="preview-badge ${esc(change.kind)}">${esc(change.text)}</span>
                ${row.starReliable === false ? '<span class="preview-warning">Star count may be inaccurate</span>' : ''}
                ${confText ? `<span>${esc(confText)}</span>` : ''}
              </div>
            </div>
            <div class="preview-controls">${starsHtml}${shardsHtml}</div>
          </div>`;
      }).join('');
    }

    function applyPreviewChange(rows, target) {
      if (target.dataset.previewCheck !== undefined) {
        rows[Number(target.dataset.previewCheck)].checked = target.checked;
        return false;
      }
      if (target.dataset.previewRelic !== undefined) {
        const idx = Number(target.dataset.previewRelic);
        rows[idx].id = target.value;
        rows[idx].checked = true;
        return true;
      }
      if (target.dataset.previewStars !== undefined) {
        const idx = Number(target.dataset.previewStars);
        rows[idx].stars = Number(target.value);
        rows[idx].checked = describeChange(rows[idx].id, rows[idx].stars, rows[idx].shards).kind !== 'same';
        return true;
      }
      if (target.dataset.previewShards !== undefined) {
        const idx = Number(target.dataset.previewShards);
        rows[idx].shards = Math.max(0, Math.trunc(Number(target.value) || 0));
        rows[idx].checked = describeChange(rows[idx].id, rows[idx].stars, rows[idx].shards).kind !== 'same';
        return true;
      }
      return false;
    }

    function applySelectedImport(rows) {
      const selected = rows.filter(row => row.checked);
      selected.forEach(row => {
        if (row.stars !== null && row.stars !== undefined) setOwned(row.id, row.stars, false);
        if (row.shards !== null && row.shards !== undefined) setShards(row.id, row.shards, false);
      });
      if (selected.length) {
        saveCollection();
        setCollectionView('owned');
      }
      return selected.length;
    }

    function openImportPreview(items, sourceLabel) {
      pendingImport = buildPendingImport(items, pendingSlotRecords);

      if (!pendingImport.length) {
        importStatus.textContent = 'No matching relics found to add.';
        return;
      }

      const changedCount = pendingImport.filter(row => row.checked).length;
      const warningText = pendingWarnings.length ? ` Warning: ${pendingWarnings.join(' ')}` : '';
      importDialogSummary.textContent = `${sourceLabel}: recognized ${pendingImport.length} relics (${changedCount} proposed changes). Review matches before saving.${warningText}`;
      renderImportPreviewRows();
      renderSlotMap();
      const hasWarning = pendingWarnings.length > 0 || pendingImport.some(row => row.starReliable === false);
      importConfirmCheckWrap.hidden = !hasWarning;
      importConfirmCheck.checked = !hasWarning;
      importConfirmButton.disabled = hasWarning;
      if (hasWarning) {
        importConfirmButton.title = 'Confirm the star counts before applying';
      } else {
        importConfirmButton.title = '';
      }
      importDialog.showModal();
    }

    function renderImportPreviewRows() {
      const scrollTop = importDialogList.scrollTop;
      importDialogList.innerHTML = renderPreviewRowsHtml(pendingImport);
      importDialogList.scrollTop = scrollTop;
    }

    importDialogList.addEventListener('change', event => {
      if (applyPreviewChange(pendingImport, event.target)) {
        renderImportPreviewRows();
      }
    });

    importCancel.addEventListener('click', () => {
      importDialog.close();
      importStatus.textContent = 'Changes canceled.';
    });
    importConfirmCheck.addEventListener('change', () => {
      importConfirmButton.disabled = !importConfirmCheck.checked && !importConfirmCheckWrap.hidden;
    });
    importDialog.addEventListener('cancel', () => {
      importStatus.textContent = 'Changes canceled.';
    });

    importDialogForm.addEventListener('submit', event => {
      event.preventDefault();
      const appliedCount = applySelectedImport(pendingImport);
      importDialog.close();
      if (appliedCount) renderQueuedScreenshots();
      importStatus.textContent = appliedCount
        ? `Confirmed and saved ${appliedCount} changes.`
        : 'No changes selected to save.';
    });

    function renderQueuedScreenshots() {
      // Rebuilding the queue must not yank the user back to the top of a review
      // list (or the page) while another recognition is reporting progress.
      const listScroll = new Map([...screenshotQueue.querySelectorAll('[data-review-list]')]
        .map(el => [el.dataset.reviewList, el.scrollTop]));
      const pageScroll = window.scrollY;
      screenshotQueue.hidden = queuedScreenshots.length === 0;
      screenshotQueue.innerHTML = queuedScreenshots.map(entry => {
        const elementOptions = screenshotElements.map(el =>
          `<option value="${esc(el)}" ${el === entry.element ? 'selected' : ''}>${esc(el)}</option>`
        ).join('');
        let reviewHtml = '';
        if (entry.review) {
          const changedCount = entry.review.rows.filter(row => row.checked).length;
          const warningText = entry.review.warnings.length ? ` Warning: ${entry.review.warnings.join(' ')}` : '';
          const summary = `Screenshot (${entry.element}): recognized ${entry.review.rows.length} relics (${changedCount} proposed changes). Review matches before saving.${warningText}`;
          const slotMapHtml = renderSlotMapHtml(entry.review.slotLayout, entry.review.slotRecords);
          const applyDisabled = entry.review.hasWarning && !entry.review.confirmChecked;
          reviewHtml = `
            <div class="screenshot-review" data-review-id="${entry.id}">
              <div class="screenshot-review-header">
                <h3>Proposed collection changes</h3>
                <p>${esc(summary)}</p>
              </div>
              ${slotMapHtml ? `<div class="import-slot-map">${slotMapHtml}</div>` : ''}
              <div class="screenshot-review-list" data-review-list="${entry.id}">
                ${renderPreviewRowsHtml(entry.review.rows)}
              </div>
              <div class="screenshot-review-footer">
                ${entry.review.hasWarning ? `<label class="confirm-check"><input type="checkbox" data-queue-confirm-check="${entry.id}" ${entry.review.confirmChecked ? 'checked' : ''}> I confirm star counts are correct</label>` : ''}
                <button class="dialog-button cancel" type="button" data-queue-cancel="${entry.id}">Cancel</button>
                <button class="dialog-button confirm" type="button" data-queue-apply="${entry.id}" ${applyDisabled ? 'disabled title="Confirm the star counts before applying"' : ''}>Apply changes</button>
              </div>
            </div>`;
        }
        return `
          <section class="screenshot-item" data-queue-id="${entry.id}">
            <div class="screenshot-item-header">
              <img class="screenshot-thumb" src="${esc(entry.image)}" alt="${esc(entry.label)}">
              <div class="screenshot-item-body">
                <div class="screenshot-item-title">${esc(entry.label)}</div>
                <div class="screenshot-item-controls">
                  <label class="element-select-label">Element
                    <select class="element-select" data-queue-element="${entry.id}" ${entry.busy ? 'disabled' : ''}>${elementOptions}</select>
                  </label>
                  <button class="screenshot-run-button" type="button" data-queue-run="${entry.id}" ${entry.busy ? 'disabled' : ''}>${entry.busy ? esc(entry.busyLabel || 'Recognizing…') : (entry.review ? 'Re-run' : 'Recognize')}</button>
                  <button class="screenshot-remove-button" type="button" data-queue-remove="${entry.id}" ${entry.busy ? 'disabled' : ''}>Remove</button>
                </div>
                <p class="screenshot-item-status">${esc(entry.status)}</p>
              </div>
            </div>
            ${reviewHtml}
          </section>`;
      }).join('');
      screenshotQueue.querySelectorAll('[data-review-list]').forEach(el => {
        const saved = listScroll.get(el.dataset.reviewList);
        if (saved !== undefined) el.scrollTop = saved;
      });
      if (window.scrollY !== pageScroll) window.scrollTo(0, pageScroll);
    }

    function setEntryStatus(entry, text) {
      entry.status = text;
      const node = screenshotQueue.querySelector(`[data-queue-id="${entry.id}"] .screenshot-item-status`);
      if (node) node.textContent = text;
    }

    function setEntryBusy(entry, busy, label) {
      entry.busy = busy;
      entry.busyLabel = busy ? (label || 'Recognizing…') : '';
      const item = screenshotQueue.querySelector(`[data-queue-id="${entry.id}"]`);
      if (!item) return;
      const runBtn = item.querySelector('[data-queue-run]');
      if (runBtn) {
        runBtn.disabled = busy;
        runBtn.textContent = busy ? entry.busyLabel : (entry.review ? 'Re-run' : 'Recognize');
      }
      const removeBtn = item.querySelector('[data-queue-remove]');
      if (removeBtn) removeBtn.disabled = busy;
      const select = item.querySelector('[data-queue-element]');
      if (select) select.disabled = busy;
    }

    async function queueScreenshot(file, defaultLabel = 'Pasted screenshot') {
      if (!file) return;
      try {
        const image = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = reject;
          reader.readAsDataURL(file);
        });
        const index = nextQueueId++;
        const name = file.name ? file.name : defaultLabel;
        queuedScreenshots.push({
          id: index,
          label: `#${index} — ${name}`,
          image,
          element: screenshotElement.value,
          status: 'Ready — choose element and click Recognize.',
          busy: false,
          busyLabel: '',
          review: null,
        });
        renderQueuedScreenshots();
        importStatus.textContent = `Added ${name} to queue (${queuedScreenshots.length} queued).`;
      } catch (error) {
        importStatus.textContent = `Failed to read screenshot: ${errorText(error)}`;
      }
    }

    function startRecognition(entryId) {
      const entry = queuedScreenshots.find(item => item.id === entryId);
      if (!entry || entry.busy) return;
      if (!screenshotImport) {
        setEntryStatus(entry, 'Screenshot recognition is unavailable in this build.');
        return;
      }
      entry.attempts = 0;
      recognizeScreenshot(entry);
    }

    async function recognizeScreenshot(entry) {
      if (!screenshotImport) {
        setEntryStatus(entry, 'Screenshot recognition is unavailable in this build.');
        setEntryBusy(entry, false);
        return;
      }
      setEntryBusy(entry, true, 'Recognizing…');
      setEntryStatus(entry, `Recognizing relics (${entry.element})…`);
      try {
        const response = await fetch(apiUrl('/api/import-screenshot'), {
          method: 'POST',
          credentials: localApi ? 'include' : 'omit',
          headers: localApi
            ? authHeaders({ 'Content-Type': 'application/json', 'X-Requested-With': 'RelicApp' })
            : { 'Content-Type': 'application/json', 'X-Requested-With': 'RelicApp' },
          body: JSON.stringify({ image: entry.image, element: entry.element }),
        });
        let serverResult;
        try {
          serverResult = await response.json();
        } catch {
          throw new Error(`Server returned an invalid response (HTTP ${response.status})`);
        }
        if (!response.ok) {
          throw new Error(errorText(serverResult.error || `Import failed (HTTP ${response.status})`));
        }
        const slotLayout = serverResult.slot_layout || [];
        const slotRecords = serverResult.slots || [];
        const warnings = serverResult.warnings || [];
        const rows = buildPendingImport(serverResult.relics || [], slotRecords);
        if (!rows.length) {
          entry.review = null;
          entry.status = 'No matching relics found to add.';
        } else {
          const hasWarning = warnings.length > 0 || rows.some(row => row.starReliable === false);
          entry.review = {
            slotLayout,
            slotRecords,
            warnings,
            rows,
            hasWarning,
            confirmChecked: !hasWarning,
          };
          entry.status = warnings.length
            ? `Warning: ${warnings.join(' ')}`
            : `Recognized ${rows.length} relics (${entry.element}).`;
        }
        entry.attempts = 0;
        setEntryBusy(entry, false);
      } catch (error) {
        handleRecognitionError(entry, error);
      } finally {
        renderQueuedScreenshots();
      }
    }

    function handleRecognitionError(entry, error) {
      entry.attempts = (entry.attempts || 0) + 1;
      if (entry.attempts <= MAX_RECOGNITION_RETRIES) {
        const delay = RETRY_BASE_DELAY_MS * 2 ** (entry.attempts - 1);
        setEntryBusy(entry, true, `Retrying (${entry.attempts}/${MAX_RECOGNITION_RETRIES})…`);
        setEntryStatus(
          entry,
          `Failed (${apiErrorText(error)}) — retrying in ${delay / 1000}s (${entry.attempts}/${MAX_RECOGNITION_RETRIES}).`,
        );
        setTimeout(() => {
          recognizeScreenshot(entry);
        }, delay);
        return;
      }
      setEntryBusy(entry, false);
      entry.status = `Failed to recognize screenshot: ${apiErrorText(error)}`;
    }

    screenshotQueue.addEventListener('change', event => {
      const target = event.target;
      if (target.dataset.queueElement !== undefined) {
        const entry = queuedScreenshots.find(item => item.id === Number(target.dataset.queueElement));
        if (entry) entry.element = target.value;
        return;
      }
      if (target.dataset.queueConfirmCheck !== undefined) {
        const entry = queuedScreenshots.find(item => item.id === Number(target.dataset.queueConfirmCheck));
        if (entry && entry.review) {
          entry.review.confirmChecked = target.checked;
          const applyBtn = screenshotQueue.querySelector(`[data-queue-apply="${entry.id}"]`);
          if (applyBtn) applyBtn.disabled = entry.review.hasWarning && !entry.review.confirmChecked;
        }
        return;
      }
      const listEl = target.closest('[data-review-list]');
      if (listEl) {
        const entry = queuedScreenshots.find(item => item.id === Number(listEl.dataset.reviewList));
        if (entry && entry.review && applyPreviewChange(entry.review.rows, target)) {
          renderQueuedScreenshots();
        }
      }
    });

    screenshotQueue.addEventListener('click', event => {
      const runBtn = event.target.closest('[data-queue-run]');
      if (runBtn) {
        startRecognition(Number(runBtn.dataset.queueRun));
        return;
      }
      const removeBtn = event.target.closest('[data-queue-remove]');
      if (removeBtn) {
        const id = Number(removeBtn.dataset.queueRemove);
        const idx = queuedScreenshots.findIndex(item => item.id === id);
        if (idx !== -1 && !queuedScreenshots[idx].busy) {
          queuedScreenshots.splice(idx, 1);
          renderQueuedScreenshots();
        }
        return;
      }
      const cancelBtn = event.target.closest('[data-queue-cancel]');
      if (cancelBtn) {
        const entry = queuedScreenshots.find(item => item.id === Number(cancelBtn.dataset.queueCancel));
        if (entry) {
          entry.review = null;
          entry.status = 'Changes canceled.';
          renderQueuedScreenshots();
        }
        return;
      }
      const applyBtn = event.target.closest('[data-queue-apply]');
      if (applyBtn) {
        const entry = queuedScreenshots.find(item => item.id === Number(applyBtn.dataset.queueApply));
        if (!entry || !entry.review) return;
        const appliedCount = applySelectedImport(entry.review.rows);
        entry.review = null;
        entry.status = appliedCount
          ? `Confirmed and saved ${appliedCount} changes.`
          : 'No changes selected to save.';
        importStatus.textContent = entry.status;
        renderQueuedScreenshots();
      }
    });

    importFile.addEventListener('change', async event => {
      const file = event.target.files[0];
      if (!file) return;
      try {
        const imported = JSON.parse(await file.text());
        let items = [];
        if (imported && typeof imported === 'object' && !Array.isArray(imported)
            && (imported.owned || imported.shards)) {
          const ownedMap = imported.owned && typeof imported.owned === 'object' ? imported.owned : {};
          const shardMap = imported.shards && typeof imported.shards === 'object' ? imported.shards : {};
          const ids = new Set([...Object.keys(ownedMap), ...Object.keys(shardMap)]);
          items = [...ids].map(id => ({
            id,
            stars: Object.hasOwn(ownedMap, id) ? Number(ownedMap[id]) : undefined,
            shards: Object.hasOwn(shardMap, id) ? Number(shardMap[id]) : undefined,
          }));
        } else {
          items = Array.isArray(imported) ? imported : imported.relics;
          if (!Array.isArray(items)) throw new Error('Missing relics list');
        }
        pendingSlotLayout = [];
        pendingSlotRecords = [];
        pendingWarnings = [];
        openImportPreview(items, `File ${file.name}`);
      } catch (error) { importStatus.textContent = `Failed to load file: ${errorText(error)}`; }
      event.target.value = '';
    });
    screenshotFile.addEventListener('change', event => {
      [...(event.target.files || [])].forEach(file => queueScreenshot(file));
      event.target.value = '';
    });
    clipboardButton.addEventListener('click', async () => {
      try {
        const items = await navigator.clipboard.read();
        let added = 0;
        for (const item of items) {
          const type = item.types.find(value => value.startsWith('image/'));
          if (type) {
            await queueScreenshot(await item.getType(type));
            added++;
          }
        }
        if (!added) throw new Error('No image in clipboard');
      } catch (error) { importStatus.textContent = `Paste an image with Ctrl+V or choose a file. (${errorText(error)})`; }
    });
    window.addEventListener('paste', event => {
      const files = [...(event.clipboardData?.files || [])].filter(item => item.type.startsWith('image/'));
      if (files.length) {
        event.preventDefault();
        files.forEach(file => queueScreenshot(file));
      }
    });
    search.addEventListener('input', render);
    const advisorData = JSON.parse(document.getElementById('advisor-data').textContent);
    const advisor = advisorData ? createAdvisor(advisorData) : null;
    const advisorBox = document.getElementById('advisor');
    const advisorNote = document.getElementById('advisor-note');
    const advisorTable = document.getElementById('advisor-table');
    const destinyRelics = document.getElementById('destiny-relics');
    let selectedRegion = null;
    const statCatalog = advisorData?.stat_catalog || [];
    const statCatalogByKey = new Map(statCatalog.map(item => [item.key, item]));
    const statGroupsKey = 'purrwikimania-stat-groups-v1';
    const statWeightsBox = document.getElementById('stat-weights');
    const statGroupsBox = document.getElementById('stat-groups');
    const statAssignmentsBox = document.getElementById('stat-assignments');
    let nextStatGroupId = 1;
    const pullCountsBox = document.getElementById('pull-counts');
    const pullCountControls = document.getElementById('pull-count-controls');
    const pullCountsKey = 'purrwikimania-pull-counts-v1';
    const pullCountMax = Number(advisorData?.config?.pull_count_max) || 500;
    const pullCountItems = [
      { key: 'Rare', label: 'Rare pulls' },
      { key: 'Epic', label: 'Epic pulls' },
      { key: 'Legendary', label: 'Legendary pulls' },
      { key: 'Mythic', label: 'Mythic pulls' },
      { key: 'DestinyFruit', label: 'Destiny Fruit uses' },
    ];
    const pullCountPresets = [1, 10, 100];
    let advisorCacheKey = null;
    let advisorCacheResult = null;

    function clampPullCount(value) {
      const number = Math.trunc(Number(value));
      return Number.isFinite(number) ? Math.max(1, Math.min(pullCountMax, number)) : 1;
    }
    function defaultPullCounts() {
      return Object.fromEntries(pullCountItems.map(item => [item.key, 1]));
    }
    function normalizePullCounts(raw) {
      const counts = defaultPullCounts();
      const source = raw && typeof raw === 'object' && raw.counts && typeof raw.counts === 'object'
        && !Array.isArray(raw.counts) ? raw.counts : raw;
      if (source && typeof source === 'object' && !Array.isArray(source)) {
        for (const item of pullCountItems) {
          if (Object.prototype.hasOwnProperty.call(source, item.key)) counts[item.key] = clampPullCount(source[item.key]);
        }
      }
      return counts;
    }
    let pullCounts = normalizePullCounts(readStoredObject(pullCountsKey, null));
    function savePullCounts() {
      writeStored(pullCountsKey, JSON.stringify({ version: 1, counts: pullCounts }));
    }
    function renderPullCounts() {
      if (!advisor) {
        pullCountsBox.hidden = true;
        return;
      }
      pullCountsBox.hidden = false;
      if (!pullCountControls.dataset.ready) {
        pullCountControls.innerHTML = pullCountItems.map(item => {
          const options = pullCountPresets.map(preset => `<option value="${preset}">${preset}</option>`).join('')
            + '<option value="custom">Custom</option>';
          return `<label class="pull-count"><span>${esc(item.label)}</span><span class="pull-count-fields">`
            + `<select data-pull-preset="${esc(item.key)}" aria-label="${esc(item.label)} preset">${options}</select>`
            + `<input type="number" min="1" max="${pullCountMax}" step="1" data-pull-custom="${esc(item.key)}" aria-label="Custom ${esc(item.label.toLowerCase())}" hidden>`
            + '</span></label>';
        }).join('');
        pullCountControls.dataset.ready = '1';
      }
      for (const item of pullCountItems) {
        const count = pullCounts[item.key];
        const preset = pullCountPresets.includes(count) ? String(count) : 'custom';
        const select = pullCountControls.querySelector(`[data-pull-preset="${item.key}"]`);
        if (select) select.value = preset;
        const input = pullCountControls.querySelector(`[data-pull-custom="${item.key}"]`);
        if (input) {
          input.max = String(pullCountMax);
          input.hidden = preset !== 'custom';
          if (document.activeElement !== input) input.value = String(count);
        }
      }
    }
    pullCountControls.addEventListener('change', event => {
      const select = event.target.closest('[data-pull-preset]');
      if (select) {
        const key = select.dataset.pullPreset;
        if (select.value === 'custom') {
          const input = pullCountControls.querySelector(`[data-pull-custom="${key}"]`);
          if (input) {
            input.hidden = false;
            input.value = String(pullCounts[key]);
            input.focus();
            input.select();
          }
          return;
        }
        pullCounts[key] = clampPullCount(select.value);
        savePullCounts();
        renderPullCounts();
        renderAdvisor();
        return;
      }
      const input = event.target.closest('[data-pull-custom]');
      if (!input) return;
      const key = input.dataset.pullCustom;
      const value = clampPullCount(input.value);
      input.value = String(value);
      pullCounts[key] = value;
      savePullCounts();
      renderPullCounts();
      renderAdvisor();
    });

    function defaultStatGroups() {
      return statCatalog.length ? [{
        id: 'all',
        name: 'All stats',
        weight: 1,
        stats: statCatalog.map(item => item.key),
      }] : [];
    }
    function clampStatWeight(value) {
      if (value === '' || value === null || value === undefined) return 1;
      const number = Number(value);
      return Number.isFinite(number) ? Math.max(0, Math.min(10, number)) : 1;
    }
    function normalizeStatGroups(raw) {
      if (!raw || !Array.isArray(raw.groups)) return null;
      const known = new Set(statCatalog.map(item => item.key));
      const usedKeys = new Set();
      const usedIds = new Set();
      const groups = [];
      raw.groups.forEach((item, index) => {
        if (!item || typeof item !== 'object') return;
        let id = typeof item.id === 'string' && item.id ? item.id : `g${index + 1}`;
        while (usedIds.has(id)) id = `g${nextStatGroupId++}`;
        usedIds.add(id);
        const stats = [];
        for (const key of Array.isArray(item.stats) ? item.stats : []) {
          if (known.has(key) && !usedKeys.has(key)) {
            usedKeys.add(key);
            stats.push(key);
          }
        }
        groups.push({
          id,
          name: String(item.name || 'Group').slice(0, 80),
          weight: clampStatWeight(item.weight),
          stats,
        });
      });
      return groups;
    }
    let statGroups = normalizeStatGroups(readStoredObject(statGroupsKey, null));
    if (statGroups === null) statGroups = defaultStatGroups();

    function saveStatGroups() {
      writeStored(statGroupsKey, JSON.stringify({ version: 1, groups: statGroups }));
    }
    function statWeights() {
      const weights = {};
      for (const group of statGroups) {
        for (const key of group.stats) weights[key] = group.weight;
      }
      return weights;
    }
    function statName(key) {
      return statCatalogByKey.get(key)?.name || key;
    }
    function newStatGroupId() {
      let id;
      do {
        id = `g${nextStatGroupId++}`;
      } while (statGroups.some(group => group.id === id));
      return id;
    }
    function statGroupsHtml() {
      if (!statGroups.length) {
        return '<p class="stat-weights-empty">No groups: every stat counts as 1.0.</p>';
      }
      return statGroups.map(group => {
        const chips = group.stats.map(key =>
          `<span class="stat-chip" title="${esc(key)}">${esc(statName(key))}</span>`
        ).join('');
        return `
          <div class="stat-group" data-stat-group="${esc(group.id)}">
            <input class="stat-group-name" data-group-name="${esc(group.id)}" value="${esc(group.name)}" aria-label="Group name">
            <label class="stat-group-weight">Weight
              <input type="number" min="0" max="10" step="0.1" value="${group.weight}" data-group-weight="${esc(group.id)}">
            </label>
            <button type="button" class="stat-group-delete" data-group-delete="${esc(group.id)}" aria-label="Delete group">×</button>
            <div class="stat-group-stats">${chips || '<span class="stat-chip muted">No stats assigned</span>'}</div>
          </div>`;
      }).join('');
    }
    function statAssignmentsHtml() {
      return statCatalog.map(item => {
        const group = statGroups.find(candidate => candidate.stats.includes(item.key));
        const options = ['<option value="">Neutral (1.0)</option>'].concat(
          statGroups.map(candidate =>
            `<option value="${esc(candidate.id)}"${group && group.id === candidate.id ? ' selected' : ''}>${esc(candidate.name)}</option>`
          )
        ).join('');
        return `<label class="stat-assign-row"><span>${esc(item.name)} <small>${esc(item.key)}</small></span><select data-stat-assign="${esc(item.key)}">${options}</select></label>`;
      }).join('');
    }
    function renderStatWeights() {
      if (!advisor || !statCatalog.length) {
        statWeightsBox.hidden = true;
        return;
      }
      statWeightsBox.hidden = false;
      statGroupsBox.innerHTML = statGroupsHtml();
      statAssignmentsBox.innerHTML = statAssignmentsHtml();
    }

    statGroupsBox.addEventListener('click', event => {
      const button = event.target.closest('[data-group-delete]');
      if (!button) return;
      statGroups = statGroups.filter(group => group.id !== button.dataset.groupDelete);
      saveStatGroups();
      renderStatWeights();
      renderAdvisor();
    });
    statGroupsBox.addEventListener('input', event => {
      const input = event.target.closest('[data-group-weight]');
      if (!input) return;
      const group = statGroups.find(candidate => candidate.id === input.dataset.groupWeight);
      if (!group) return;
      const number = Number(input.value);
      group.weight = clampStatWeight(input.value);
      // keep a value the browser accepted while typing; show the clamped value when out of range
      if (input.value !== '' && number !== group.weight) input.value = String(group.weight);
      saveStatGroups();
      renderAdvisor();
    });
    statGroupsBox.addEventListener('change', event => {
      const weightInput = event.target.closest('[data-group-weight]');
      if (weightInput) {
        const group = statGroups.find(candidate => candidate.id === weightInput.dataset.groupWeight);
        if (group) {
          weightInput.value = String(group.weight);
          saveStatGroups();
          renderAdvisor();
        }
        return;
      }
      const input = event.target.closest('[data-group-name]');
      if (!input) return;
      const group = statGroups.find(candidate => candidate.id === input.dataset.groupName);
      if (!group) return;
      group.name = input.value.trim().slice(0, 80) || 'Group';
      saveStatGroups();
      renderStatWeights();
      renderAdvisor();
    });
    document.getElementById('add-stat-group').addEventListener('click', () => {
      statGroups.push({ id: newStatGroupId(), name: `Group ${statGroups.length + 1}`, weight: 1, stats: [] });
      saveStatGroups();
      renderStatWeights();
      renderAdvisor();
    });
    document.getElementById('reset-stat-groups').addEventListener('click', () => {
      statGroups = defaultStatGroups();
      saveStatGroups();
      renderStatWeights();
      renderAdvisor();
    });
    statAssignmentsBox.addEventListener('change', event => {
      const select = event.target.closest('[data-stat-assign]');
      if (!select) return;
      const key = select.dataset.statAssign;
      for (const group of statGroups) {
        group.stats = group.stats.filter(candidate => candidate !== key);
      }
      if (select.value) {
        const group = statGroups.find(candidate => candidate.id === select.value);
        if (group) group.stats.push(key);
      }
      saveStatGroups();
      renderStatWeights();
      renderAdvisor();
    });

    function mainStatLabel(relic, stars) {
      const text = relic.calculated_stats_by_star?.[String(stars)] ?? relic.calculated_stats ?? '';
      const main = text.includes('; ') ? text.slice(text.lastIndexOf('; ') + 2).trim() : text.trim();
      const match = main.match(/^(.*?)\s+([+-].*)$/);
      return match ? `${match[2]} ${match[1]}` : main;
    }
    function renderDestinyRelics() {
      if (!selectedRegion) {
        destinyRelics.hidden = true;
        destinyRelics.innerHTML = '';
        return;
      }
      const items = relics
        .filter(r => r.region_name === selectedRegion.region && String(r.pool_id) === String(selectedRegion.seriesId))
        .sort((a, b) => qualityOrder.indexOf(a.quality) - qualityOrder.indexOf(b.quality));
      if (!items.length) {
        destinyRelics.hidden = true;
        destinyRelics.innerHTML = '';
        return;
      }
      const cards = items.map(r => {
        const isOwned = Object.hasOwn(owned, String(r.id));
        const stars = isOwned ? owned[String(r.id)] || 0 : 0;
        const stat = mainStatLabel(r, stars);
        return `<div class="destiny-card q-${esc(r.quality)}${isOwned ? '' : ' unowned'}" title="${esc(r.name)} — ${esc(qualityLabel(r.quality))}" aria-label="${esc(r.name)}, ${stars} stars, ${esc(stat)}">
          <img src="${esc(r.image_url)}" alt="${esc(r.name)}" loading="lazy">
          <span class="destiny-card-stars" aria-label="${stars} of 6 stars">${stars}★</span>
          <span class="destiny-card-stat">${esc(stat)}</span>
        </div>`;
      }).join('');
      const seriesName = items[0].pool_name ? `${items[0].map_name || ''} — ${items[0].pool_name}` : (items[0].map_name || '');
      destinyRelics.innerHTML = `<div class="destiny-relics-head"><strong>${esc(selectedRegion.region)}</strong>${seriesName ? `<span>${esc(seriesName)}</span>` : ''}</div><div class="destiny-cards">${cards}</div>`;
      destinyRelics.hidden = false;
    }

    function advisorResult() {
      const weights = statWeights();
      const counts = { ...pullCounts };
      const key = JSON.stringify([owned, shards, weights, counts]);
      if (advisorCacheKey === key && advisorCacheResult) return advisorCacheResult;
      const result = advisor.recommend(owned, weights, shards, counts);
      advisorCacheKey = key;
      advisorCacheResult = result;
      return result;
    }

    function renderAdvisor() {
      if (!advisor) {
        advisorNote.textContent = 'Pull advisor unavailable: run scraper_relics.py (needs outputs/relics-source.json) and rebuild the page.';
        return;
      }
      if (!advisorBox.open) return;
      const result = advisorResult();
      const counts = result.pulls || pullCounts;
      const byRarity = Object.fromEntries(Object.entries(result.by_rarity).map(([rarity, options]) => {
        const allowed = options.filter(o => isSeriesUnlocked(o.series_id));
        const best = allowed.length ? allowed[0].ev : 0;
        return [rarity, allowed.map(o => ({ ...o, index: best ? 100 * o.ev / best : 0 }))];
      }));
      const destinyAllowed = (result.destiny_fruit || []).filter(o => isSeriesUnlocked(o.series_id));
      const destinyBest = destinyAllowed.length ? destinyAllowed[0].ev : 0;
      const destiny = destinyAllowed.map(o => ({ ...o, index: destinyBest ? 100 * o.ev / destinyBest : 0 }));
      if (selectedRegion && !destiny.some(o => o.region === selectedRegion.region && String(o.series_id) === String(selectedRegion.seriesId))) {
        selectedRegion = null;
      }
      advisorNote.textContent = 'Best series for each pull rarity and best regions for Destiny Fruit, updated with your collection, owned shards, stat weights and planned pull counts (index = estimated score based on the advisor model; best series of that rarity / best region = 100; owned/total relics of that rarity in the series; Destiny Fruit drop chances: Rare 1.6%, Epic 0.5%, Legendary 0.15%). Counts above 1 simulate each pull sequentially on the expected relic state. Click a region to show its relics, or a series to open it. '
        + result.warnings.join(' ')
        + (unlockedCount < unlockOrder.length ? ' Locked series are excluded.' : '');
      const destinyItems = destiny.length && destiny[0].ev > 0
        ? destiny.slice(0, 5).map((o, i) => {
          const open = selectedRegion && o.region === selectedRegion.region && String(o.series_id) === String(selectedRegion.seriesId);
          const classes = `${i === 0 ? 'best ' : ''}${open ? 'selected' : ''}`.trim();
          return `<li${classes ? ` class="${classes}"` : ''}><button type="button" data-advisor-region="${esc(o.region)}" data-advisor-region-series="${esc(o.series_id)}" aria-expanded="${Boolean(open)}" title="${esc(o.series)} — expected power for ${o.pulls} use${o.pulls === 1 ? '' : 's'}: ${o.ev.toFixed(2)}"><span class="advisor-destiny-name">${esc(o.region)}<small>${esc(o.series)}</small></span><span>${o.index.toFixed(1)}</span></button></li>`;
        }).join('')
        : '<li><button type="button" disabled>Nothing to gain</button></li>';
      advisorTable.innerHTML = Object.entries(byRarity).map(([rarity, options]) => {
        const items = options.length && options[0].ev > 0
          ? options.slice(0, 5).map((o, i) => `<li${i === 0 ? ' class="best"' : ''}><button type="button" data-advisor-series="${esc(o.series_id)}" title="${esc(o.series)} — expected power for ${o.pulls} pull${o.pulls === 1 ? '' : 's'}: ${o.ev.toFixed(2)}"><span>${esc(o.series)}</span><span>${o.index.toFixed(1)} <small>${o.owned}/${o.total}</small></span></button></li>`).join('')
          : '<li><button type="button" disabled>Nothing to gain</button></li>';
        return `<div class="advisor-col"><h3>${esc(rarity)} pulls · ${counts[rarity] ?? 1}</h3><ol>${items}</ol></div>`;
      }).join('') + `<div class="advisor-col advisor-destiny"><h3>Destiny Fruit · ${counts.DestinyFruit ?? 1} use${(counts.DestinyFruit ?? 1) === 1 ? '' : 's'}</h3><ol>${destinyItems}</ol></div>`;
      renderDestinyRelics();
    }
    advisorBox.addEventListener('toggle', () => {
      renderPullCounts();
      renderAdvisor();
    });
    advisorTable.addEventListener('click', event => {
      const regionButton = event.target.closest('[data-advisor-region]');
      if (regionButton) {
        const region = regionButton.dataset.advisorRegion;
        const seriesId = regionButton.dataset.advisorRegionSeries;
        if (selectedRegion && selectedRegion.region === region && String(selectedRegion.seriesId) === String(seriesId)) {
          selectedRegion = null;
        } else {
          selectedRegion = { region, seriesId };
        }
        renderAdvisor();
        return;
      }
      const button = event.target.closest('[data-advisor-series]');
      if (!button) return;
      setFilterMode('series');
      selectSeries(button.dataset.advisorSeries);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
    renderStatWeights();
    renderPullCounts();
    render();
    (async () => {
      await updateAccountUI();
      await loadCollection();
    })();
  })();
