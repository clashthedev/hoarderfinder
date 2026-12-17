<script lang="ts">
  import { onMount } from 'svelte';

  type Progress = { id: string; status: string; path: string | null; error: string | null; scan_id: number | null };
  type Item = {
    path: string;
    size: number;
    category: string;
    reason: string;
    safety: string;
    needs_admin: boolean;
    score: number;
  };
  type Directory = { name: string; path: string };
  type HistoryEntry = { id: number; finished: number | null; status: string; item_count: number; item_bytes: number };
  type DirectoryRow = Directory & { depth: number };
  type PathGroup = { path: string; children: PathGroup[]; items: Item[] };
  type ResultRow =
    | { kind: 'directory'; group: PathGroup; depth: number; items: Item[] }
    | { kind: 'item'; item: Item; depth: number };
  type Slice = { label: string; count: number; color: string };

  const fragment = new URLSearchParams(location.hash.slice(1));
  const supplied = fragment.get('token');
  if (supplied) {
    sessionStorage.setItem('hoarderfinder-token', supplied);
    history.replaceState(null, '', location.pathname);
  }
  const token = sessionStorage.getItem('hoarderfinder-token') || '';

  const colors = ['#d97841', '#657e58', '#d2ad54', '#58768a', '#9d6d75', '#768b89', '#a87f51'];
  const photoExtensions = new Set(['.jpg', '.jpeg', '.png', '.gif', '.webp', '.heic', '.tif', '.tiff', '.bmp', '.avif']);
  const videoExtensions = new Set(['.mp4', '.mov', '.mkv', '.avi', '.webm', '.mpeg', '.mpg', '.m4v']);
  const documentExtensions = new Set(['.pdf', '.doc', '.docx', '.odt', '.rtf', '.txt', '.md', '.xls', '.xlsx', '.ppt', '.pptx', '.csv']);
  const archiveExtensions = new Set(['.zip', '.7z', '.rar', '.tar', '.gz', '.bz2', '.xz', '.iso']);

  let system: { device_id: string; is_admin: boolean } | null = null;
  let rootDirectories: Directory[] = [];
  let directoryChildren: Record<string, Directory[]> = {};
  let expandedDirectories = new Set<string>();
  let collapsedGroups = new Set<string>();
  let selectedRoots: string[] = [];
  let selectedItems = new Set<string>();
  let manualPath = '';
  let search = '';
  let groupBy: 'category' | 'path' = 'category';
  let browseBusy = '';
  let busy = false;
  let progress: Progress | null = null;
  let results: Item[] = [];
  let historyEntries: HistoryEntry[] = [];
  let error = token ? '' : 'Token di sessione mancante. Apri il collegamento avviato da HoarderFinder.';
  let browseError = '';

  async function api(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    headers.set('Authorization', `Bearer ${token}`);
    const response = await fetch(path, { ...init, headers });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || `Richiesta non riuscita (${response.status})`);
    }
    return response;
  }

  async function loadDirectory(path: string | null): Promise<boolean> {
    browseBusy = path || 'filesystem';
    browseError = '';
    try {
      const query = path === null ? '' : `?path=${encodeURIComponent(path)}`;
      const data = await (await api(`/api/v1/browse${query}`)).json();
      if (path === null) rootDirectories = data.directories;
      else directoryChildren = { ...directoryChildren, [path]: data.directories };
      return true;
    } catch (e) {
      browseError = e instanceof Error ? e.message : 'Impossibile leggere le cartelle.';
      return false;
    } finally {
      browseBusy = '';
    }
  }

  async function loadSystem(): Promise<void> {
    try {
      system = await (await api('/api/v1/system')).json();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Stato del dispositivo non disponibile.';
    }
  }

  async function loadHistory(): Promise<void> {
    try {
      historyEntries = await (await api('/api/v1/history?limit=1')).json();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Cronologia scansioni non disponibile.';
    }
  }

  onMount(() => {
    if (token) {
      void loadDirectory(null);
      void loadSystem();
      void loadHistory();
    }
  });

  async function toggleDirectory(directory: Directory): Promise<void> {
    const next = new Set(expandedDirectories);
    if (next.has(directory.path)) {
      next.delete(directory.path);
      expandedDirectories = next;
      return;
    }
    if (directoryChildren[directory.path] === undefined) {
      const loaded = await loadDirectory(directory.path);
      if (!loaded) return;
    }
    next.add(directory.path);
    expandedDirectories = next;
  }

  function toggleRoot(path: string): void {
    selectedRoots = selectedRoots.includes(path)
      ? selectedRoots.filter((selected) => selected !== path)
      : [...selectedRoots, path];
  }

  async function addManualPath(): Promise<void> {
    const path = manualPath.trim();
    if (!path) return;
    const loaded = await loadDirectory(path);
    if (loaded) {
      if (!selectedRoots.includes(path)) selectedRoots = [...selectedRoots, path];
      manualPath = '';
    }
  }

  async function start(): Promise<void> {
    busy = true;
    error = '';
    progress = null;
    results = [];
    selectedItems = new Set();
    try {
      const response = await api('/api/v1/scans', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ roots: selectedRoots })
      });
      const { id } = await response.json();
      const stream = await api(`/api/v1/scans/${id}/events`);
      if (!stream.body) throw new Error('Flusso di avanzamento non disponibile.');
      const reader = stream.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const messages = buffer.split('\n\n');
        buffer = messages.pop() || '';
        for (const message of messages) {
          if (message.startsWith('data: ')) progress = JSON.parse(message.slice(6));
        }
      }
      if (!progress || progress.status === 'running') throw new Error('Il flusso di avanzamento si è interrotto.');
      if (progress.status === 'failed') throw new Error(progress.error || 'Scansione non riuscita.');
      results = await (await api(`/api/v1/scans/${id}/results`)).json();
      await loadHistory();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Si è verificato un errore inatteso.';
    } finally {
      busy = false;
    }
  }

  function size(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`;
    const units = ['KB', 'MB', 'GB', 'TB'];
    let value = bytes / 1024;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
      value /= 1024;
      unit++;
    }
    return `${value.toFixed(1)} ${units[unit]}`;
  }

  function date(timestamp: number | null | undefined): string {
    if (!timestamp) return 'Nessuna scansione';
    return new Intl.DateTimeFormat('it-IT', { dateStyle: 'medium', timeStyle: 'short' }).format(timestamp * 1000);
  }

  function extension(path: string): string {
    const name = path.split(/[\\/]/).pop() || '';
    const index = name.lastIndexOf('.');
    return index > 0 ? name.slice(index).toLowerCase() : '';
  }

  function fileType(item: Item): string | null {
    if (item.category === 'Build/cache artifacts' || item.category === 'Empty folders') return null;
    const ext = extension(item.path);
    if (photoExtensions.has(ext)) return 'Foto';
    if (videoExtensions.has(ext)) return 'Video';
    if (documentExtensions.has(ext)) return 'Documenti';
    if (archiveExtensions.has(ext)) return 'Archivi';
    return 'Altri file';
  }

  $: totalBytes = results.reduce((sum, item) => sum + item.size, 0);
  $: reviewCount = results.filter((item) => item.safety === 'review').length;
  $: latestScan = historyEntries[0];
  $: filteredResults = results.filter((item) => {
    const query = search.trim().toLocaleLowerCase();
    return !query || `${item.path} ${item.category} ${item.reason}`.toLocaleLowerCase().includes(query);
  });
  $: categorySlices = makeSlices(filteredResults.map((item) => item.category));
  $: typeSlices = makeSlices(filteredResults.map(fileType).filter((type): type is string => type !== null));
  $: directoryRows = flattenDirectories(rootDirectories, directoryChildren, expandedDirectories);
  $: pathRows = flattenGroups(buildPathGroups(filteredResults), collapsedGroups);
  $: categoryGroups = Array.from(new Set(filteredResults.map((item) => item.category))).sort((a, b) => a.localeCompare(b));

  function makeSlices(labels: string[]): Slice[] {
    const counts = new Map<string, number>();
    for (const label of labels) counts.set(label, (counts.get(label) || 0) + 1);
    return [...counts.entries()]
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .map(([label, count], index) => ({ label, count, color: colors[index % colors.length] }));
  }

  function pieBackground(slices: Slice[]): string {
    const total = slices.reduce((sum, slice) => sum + slice.count, 0);
    if (!total) return '#e7e4dc';
    let cursor = 0;
    const stops = slices.map((slice) => {
      const start = cursor;
      cursor += (slice.count / total) * 100;
      return `${slice.color} ${start}% ${cursor}%`;
    });
    return `conic-gradient(${stops.join(', ')})`;
  }

  function flattenDirectories(
    roots: Directory[],
    children: Record<string, Directory[]>,
    expanded: Set<string>
  ): DirectoryRow[] {
    const rows: DirectoryRow[] = [];
    const append = (directory: Directory, depth: number) => {
      rows.push({ ...directory, depth });
      if (expanded.has(directory.path)) {
        for (const child of children[directory.path] || []) append(child, depth + 1);
      }
    };
    roots.forEach((root) => append(root, 0));
    return rows;
  }

  function buildPathGroups(items: Item[]): PathGroup[] {
    const roots: PathGroup[] = [];
    const lookup = new Map<string, PathGroup>();
    for (const item of items) {
      const path = item.path.replace(/\\/g, '/');
      const drive = path.match(/^[A-Za-z]:\//)?.[0];
      const rootPath = drive || (path.startsWith('/') ? '/' : '');
      const segments = path.slice(rootPath.length).split('/').filter(Boolean);
      let currentPath = rootPath;
      let parent: PathGroup | null = null;
      for (const segment of segments.slice(0, -1)) {
        currentPath = currentPath === '/' ? `/${segment}` : `${currentPath}${currentPath.endsWith('/') ? '' : '/'}${segment}`;
        let group = lookup.get(currentPath);
        if (!group) {
          group = { path: currentPath, children: [], items: [] };
          lookup.set(currentPath, group);
          if (parent) parent.children.push(group);
          else roots.push(group);
        }
        parent = group;
      }
      if (parent) parent.items.push(item);
      else {
        const group = { path: rootPath || path, children: [], items: [item] };
        roots.push(group);
      }
    }
    return roots;
  }

  function descendants(group: PathGroup): Item[] {
    return [...group.items, ...group.children.flatMap(descendants)];
  }

  function flattenGroups(groups: PathGroup[], collapsed: Set<string>): ResultRow[] {
    const rows: ResultRow[] = [];
    const append = (group: PathGroup, depth: number) => {
      const items = descendants(group);
      rows.push({ kind: 'directory', group, depth, items });
      if (collapsed.has(group.path)) return;
      group.items.forEach((item) => rows.push({ kind: 'item', item, depth: depth + 1 }));
      group.children.forEach((child) => append(child, depth + 1));
    };
    groups.forEach((group) => append(group, 0));
    return rows;
  }

  function toggleGroup(group: PathGroup): void {
    const next = new Set(collapsedGroups);
    if (next.has(group.path)) next.delete(group.path);
    else next.add(group.path);
    collapsedGroups = next;
  }

  function allSelected(items: Item[]): boolean {
    return items.length > 0 && items.every((item) => selectedItems.has(item.path));
  }

  function toggleItems(items: Item[]): void {
    const next = new Set(selectedItems);
    const shouldSelect = !allSelected(items);
    for (const item of items) {
      if (shouldSelect) next.add(item.path);
      else next.delete(item.path);
    }
    selectedItems = next;
  }

  function toggleItem(path: string): void {
    const next = new Set(selectedItems);
    if (next.has(path)) next.delete(path);
    else next.add(path);
    selectedItems = next;
  }
</script>

<svelte:head>
  <meta name="description" content="Scansiona cartelle locali e consulta i file da esaminare." />
  <meta name="theme-color" content="#202521" />
</svelte:head>

<header class="topbar">
  <div class="brand">
    <svg class="brand-mark" viewBox="0 0 64 64" aria-hidden="true">
      <path d="M9 19 5 7l17 7c7-3 15-3 22 0l15-7-4 15c4 8 3 19-2 26-5 7-13 11-21 11S16 55 11 48C5 39 5 28 9 19Z" fill="#d9a25e" stroke="#181d1b" stroke-width="3" stroke-linejoin="round" />
      <path d="m9 24 13-7 10 5 10-5 13 7-5 13-11-3-7 7-7-7-11 3Z" fill="#272b28" />
      <circle cx="23" cy="27" r="3" fill="#f3e8cd" /><circle cx="41" cy="27" r="3" fill="#f3e8cd" />
      <path d="m27 40 5-3 5 3-5 5Z" fill="#272b28" /><path d="m26 47 6-2 6 2-6 5Z" fill="#ad4e3e" />
      <path d="m7 12 11 5m39-5-10 5" stroke="#272b28" stroke-width="3" stroke-linecap="round" />
      <path d="M9 17c7-7 28-10 46 0-5-11-14-14-23-14S14 7 9 17Z" fill="#333c37" stroke="#181d1b" stroke-width="3" />
    </svg>
    <span>Hoarder<span class="brand-accent">Finder</span></span>
  </div>
  <div class="topbar-meta"><span class="live-dot"></span> SCANSIONE LOCALE</div>
</header>

<main class="layout">
  <aside class="sidebar" aria-label="Selezione cartelle">
    <div class="section-title"><span class="step">01</span><h2>Sorgenti</h2></div>
    <p class="muted small">Scegli una o più cartelle da controllare sul dispositivo locale.</p>

    <div class="device-label">
      <span class="device-icon" aria-hidden="true">▣</span>
      <span>{system?.device_id || 'Dispositivo locale'}</span>
    </div>

    {#if browseBusy === 'filesystem' && rootDirectories.length === 0}
      <p class="muted small" role="status">Lettura dei volumi…</p>
    {:else if rootDirectories.length === 0 && !browseError}
      <p class="muted small">Nessun volume disponibile.</p>
    {/if}

    <div class="directory-tree" aria-label="Cartelle del dispositivo">
      {#each directoryRows as directory (directory.path)}
        <div class="tree-row" style={`--depth:${directory.depth}`}>
          <button
            class="tree-toggle"
            type="button"
            aria-label={`${expandedDirectories.has(directory.path) ? 'Comprimi' : 'Espandi'} ${directory.path}`}
            aria-expanded={expandedDirectories.has(directory.path)}
            on:click={() => toggleDirectory(directory)}
          >{expandedDirectories.has(directory.path) ? '−' : '+'}</button>
          <input
            type="checkbox"
            aria-label={`Seleziona ${directory.path}`}
            checked={selectedRoots.includes(directory.path)}
            on:change={() => toggleRoot(directory.path)}
          />
          <span class="folder-icon" aria-hidden="true">▰</span>
          <span class="tree-path">{directory.path}</span>
        </div>
        {#if expandedDirectories.has(directory.path) && (directoryChildren[directory.path]?.length || 0) === 0}
          <p class="tree-empty" style={`--depth:${directory.depth + 1}`}>Nessuna sottocartella</p>
        {/if}
      {/each}
    </div>

    {#if browseError}<p class="error small" role="alert">{browseError}</p>{/if}

    <form class="manual-path" on:submit|preventDefault={addManualPath}>
      <label for="manual-path">Aggiungi un percorso</label>
      <div class="path-input">
        <input id="manual-path" bind:value={manualPath} placeholder="/home/utente/Cartella" disabled={busy} />
        <button type="submit" class="icon-button" aria-label="Aggiungi cartella" disabled={!manualPath.trim() || !!browseBusy}>+</button>
      </div>
    </form>

    <div class="selected-roots">
      <h3>Cartelle selezionate <span>{selectedRoots.length}</span></h3>
      {#if selectedRoots.length === 0}
        <p class="muted small">Nessuna selezione: verranno usate le cartelle predefinite.</p>
      {:else}
        {#each selectedRoots as path (path)}
          <div class="selected-root">
            <span>{path}</span>
            <button type="button" aria-label={`Rimuovi ${path}`} on:click={() => toggleRoot(path)}>×</button>
          </div>
        {/each}
      {/if}
    </div>

    <button class="scan-button" type="button" on:click={start} disabled={busy || !token}>
      <span aria-hidden="true">{busy ? '◌' : '⌕'}</span>
      {busy ? 'Scansione in corso…' : 'Avvia scansione'}
    </button>
    <p class="privacy-note"><span aria-hidden="true">⌑</span> Nessun file viene eliminato.</p>
  </aside>

  <section class="dashboard">
    <div class="welcome-row">
      <div>
        <p class="eyebrow">IL TUO SPAZIO, SOTTO INDAGINE</p>
        <h1>Facciamo luce<br />sui tuoi file.</h1>
        <p class="welcome-copy">Trova file che potresti voler rivedere. La scelta resta sempre tua.</p>
      </div>
      <div class:searching={busy} class="mascot-card" aria-label={busy ? 'Il detective sta cercando' : 'Detective HoarderFinder'}>
        <svg viewBox="0 0 240 180" role="img" aria-labelledby="detective-title">
          <title id="detective-title">Procione detective con cappello e cravatta</title>
          <ellipse cx="123" cy="160" rx="72" ry="9" fill="#202521" opacity=".12" />
          <path class="search-beam" d="M172 70c28-12 45 4 52 24-20-4-37 0-48 18Z" fill="#e1ae55" opacity=".38" />
          <path d="M91 111c-20 1-30 14-28 30 3 17 20 24 36 16l8-15Z" fill="#d7a260" stroke="#272b28" stroke-width="4" />
          <path d="M75 132c9 1 17 6 21 15m-24-4 13 7" fill="none" stroke="#272b28" stroke-width="5" stroke-linecap="round" />
          <path d="M86 89c1-21 17-39 39-39 26 0 44 20 43 47l-6 30c-4 20-20 34-40 34-21 0-37-15-41-34Z" fill="#d9a25e" stroke="#272b28" stroke-width="4" />
          <path d="m87 102 20-12 18 7 17-7 23 13-7 21-18-5-15 13-14-13-19 5Z" fill="#272b28" />
          <ellipse cx="111" cy="107" rx="4" ry="5" fill="#f4ead4" /><ellipse cx="145" cy="107" rx="4" ry="5" fill="#f4ead4" />
          <path d="m123 125 7-4 7 4-7 7Z" fill="#272b28" />
          <path d="m120 138 10-4 10 4-10 9Z" fill="#ab4b3b" stroke="#272b28" stroke-width="2" />
          <path d="M94 56 84 34l29 10c13-6 30-7 45-1l25-9-9 27" fill="#d9a25e" stroke="#272b28" stroke-width="4" stroke-linejoin="round" />
          <path d="M82 45c10-21 27-32 48-32 24 0 40 12 52 33-27-12-72-13-100-1Z" fill="#354039" stroke="#272b28" stroke-width="4" />
          <path d="M78 47c28-10 76-10 105 0" fill="none" stroke="#272b28" stroke-width="6" stroke-linecap="round" />
          <path d="M100 153 89 167m56-15 12 14" stroke="#272b28" stroke-width="7" stroke-linecap="round" />
          <g class="magnifier">
            <circle cx="187" cy="118" r="17" fill="#f4ead4" stroke="#272b28" stroke-width="5" />
            <path d="m199 131 15 16" stroke="#272b28" stroke-width="7" stroke-linecap="round" />
            <circle cx="187" cy="118" r="10" fill="none" stroke="#d9a25e" stroke-width="3" />
          </g>
        </svg>
        <span class="mascot-caption">{busy ? 'Ricerca in corso' : 'Detective Hoarder'}</span>
      </div>
    </div>

    <div class="stats-grid" aria-label="Riepilogo scansione">
      <article class="stat-card">
        <span class="stat-label">ELEMENTI TROVATI</span>
        <strong>{results.length}</strong>
        <span class="stat-foot">nella scansione più recente</span>
      </article>
      <article class="stat-card accent-card">
        <span class="stat-label">SPAZIO POTENZIALE</span>
        <strong>{size(totalBytes)}</strong>
        <span class="stat-foot">dimensione degli elementi trovati</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">DA ESAMINARE</span>
        <strong>{reviewCount}</strong>
        <span class="stat-foot">classificati con cautela</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">ULTIMA SCANSIONE</span>
        <strong class="date-stat">{date(latestScan?.finished)}</strong>
        <span class="stat-foot">{latestScan ? `${latestScan.item_count} elementi registrati` : 'Nessuna scansione registrata'}</span>
      </article>
    </div>

    <div class="status-strip" role="status">
      <span class:admin-ok={system?.is_admin} class="status-icon" aria-hidden="true">{system ? (system.is_admin ? '✓' : '!') : '·'}</span>
      <span>
        {#if system}
          {system.is_admin ? 'Scansione eseguita con privilegi amministrativi.' : 'Scansione eseguita senza privilegi amministrativi.'}
        {:else}
          Privilegi del processo non verificati.
        {/if}
      </span>
      <span class="status-device">{system?.device_id || 'Dispositivo locale'}</span>
    </div>

    {#if busy && progress}
      <div class="progress-panel" aria-live="polite">
        <span class="spinner" aria-hidden="true"></span>
        <div><strong>Il detective è al lavoro</strong><p>{progress.path || 'Preparazione della scansione…'}</p></div>
        <span class="progress-state">IN CORSO</span>
      </div>
    {/if}
    {#if error}<p class="error error-banner" role="alert">{error}</p>{/if}

    {#if results.length > 0}
      <div class="charts-grid">
        <article class="chart-card">
          <div class="card-heading"><div><p class="eyebrow">CLASSIFICAZIONE</p><h2>Cosa è emerso</h2></div><span class="chart-total">{filteredResults.length}</span></div>
          {#if categorySlices.length}
            <div class="chart-content">
              <div class="pie" style={`background:${pieBackground(categorySlices)}`} role="img" aria-label="Distribuzione per categoria">
                <span>{filteredResults.length}<small>elementi</small></span>
              </div>
              <ul class="legend">
                {#each categorySlices as slice (slice.label)}
                  <li><span class="legend-dot" style={`--slice:${slice.color}`}></span><span>{slice.label}</span><strong>{slice.count}</strong></li>
                {/each}
              </ul>
            </div>
          {:else}<p class="chart-empty">Nessun dato di categoria disponibile.</p>{/if}
        </article>
        <article class="chart-card">
          <div class="card-heading"><div><p class="eyebrow">TIPOLOGIA</p><h2>Tipi di file</h2></div><span class="chart-total">{typeSlices.reduce((sum, slice) => sum + slice.count, 0)}</span></div>
          {#if typeSlices.length}
            <div class="chart-content">
              <div class="pie" style={`background:${pieBackground(typeSlices)}`} role="img" aria-label="Distribuzione per tipologia di file">
                <span>{typeSlices.reduce((sum, slice) => sum + slice.count, 0)}<small>file</small></span>
              </div>
              <ul class="legend">
                {#each typeSlices as slice (slice.label)}
                  <li><span class="legend-dot" style={`--slice:${slice.color}`}></span><span>{slice.label}</span><strong>{slice.count}</strong></li>
                {/each}
              </ul>
            </div>
            <p class="chart-note">Tipologia ricavata dall’estensione dei candidati file; le cartelle non sono incluse.</p>
          {:else}<p class="chart-empty">Nessun file classificabile per tipologia.</p>{/if}
        </article>
      </div>

      <section class="results-section" aria-labelledby="results-title">
        <div class="results-header">
          <div><p class="eyebrow">RISULTATI REALI DELLA SCANSIONE</p><h2 id="results-title">Elementi da rivedere</h2></div>
          <span class="result-count">{filteredResults.length} / {results.length}</span>
        </div>
        <div class="result-toolbar">
          <label class="searchbox">
            <span aria-hidden="true">⌕</span>
            <input aria-label="Cerca nei risultati" bind:value={search} placeholder="Cerca nome, percorso o categoria…" />
          </label>
          <div class="view-switch" role="group" aria-label="Raggruppa i risultati">
            <button type="button" class:active={groupBy === 'category'} aria-pressed={groupBy === 'category'} on:click={() => groupBy = 'category'}>Categoria</button>
            <button type="button" class:active={groupBy === 'path'} aria-pressed={groupBy === 'path'} on:click={() => groupBy = 'path'}>Percorso</button>
          </div>
        </div>

        {#if selectedItems.size}
          <p class="selection-note">{selectedItems.size} elementi selezionati per la revisione. La pulizia non è disponibile in questa versione.</p>
        {/if}

        {#if filteredResults.length === 0}
          <p class="empty-state">{results.length ? 'Nessun risultato corrisponde alla ricerca.' : 'La scansione è completa: nessun elemento classificato.'}</p>
        {:else if groupBy === 'category'}
          <div class="result-groups">
            {#each categoryGroups as category (category)}
              {@const groupItems = filteredResults.filter((item) => item.category === category)}
              <section class="result-group">
                <div class="group-heading">
                  <label><input type="checkbox" checked={allSelected(groupItems)} on:change={() => toggleItems(groupItems)} aria-label={`Seleziona tutti gli elementi di ${category}`} /><span>{category}</span></label>
                  <span>{groupItems.length} elementi</span>
                </div>
                {#each groupItems as item (item.path)}
                  <article class="result-item">
                    <label class="item-check"><input type="checkbox" checked={selectedItems.has(item.path)} on:change={() => toggleItem(item.path)} aria-label={`Seleziona ${item.path}`} /></label>
                    <div class="item-main">
                      <div class="item-tags"><span class:tag-safe={item.safety === 'safe'} class:tag-review={item.safety !== 'safe'} class="safety-tag">{item.safety === 'safe' ? 'Basso rischio' : 'Da esaminare'}</span>{#if item.needs_admin}<span class="admin-tag">Richiede privilegi</span>{/if}</div>
                      <p class="item-path">{item.path}</p>
                      <p class="item-reason">{item.reason}</p>
                    </div>
                    <strong class="item-size">{size(item.size)}</strong>
                  </article>
                {/each}
              </section>
            {/each}
          </div>
        {:else}
          <div class="result-groups path-groups">
            {#each pathRows as row}
              {#if row.kind === 'directory'}
                <div class="path-group-heading" style={`--depth:${row.depth}`}>
                  <button type="button" class="tree-toggle" aria-label={`Comprimi o espandi ${row.group.path}`} aria-expanded={!collapsedGroups.has(row.group.path)} on:click={() => toggleGroup(row.group)}>{collapsedGroups.has(row.group.path) ? '+' : '−'}</button>
                  <input type="checkbox" checked={allSelected(row.items)} on:change={() => toggleItems(row.items)} aria-label={`Seleziona tutti gli elementi in ${row.group.path}`} />
                  <span class="group-path">{row.group.path}</span>
                  <span class="group-count">{row.items.length}</span>
                </div>
              {:else}
                <article class="result-item path-item" style={`--depth:${row.depth}`}>
                  <label class="item-check"><input type="checkbox" checked={selectedItems.has(row.item.path)} on:change={() => toggleItem(row.item.path)} aria-label={`Seleziona ${row.item.path}`} /></label>
                  <div class="item-main">
                    <div class="item-tags"><span class:tag-safe={row.item.safety === 'safe'} class:tag-review={row.item.safety !== 'safe'} class="safety-tag">{row.item.safety === 'safe' ? 'Basso rischio' : 'Da esaminare'}</span>{#if row.item.needs_admin}<span class="admin-tag">Richiede privilegi</span>{/if}</div>
                    <p class="item-path">{row.item.path}</p>
                    <p class="item-reason">{row.item.category} · {row.item.reason}</p>
                  </div>
                  <strong class="item-size">{size(row.item.size)}</strong>
                </article>
              {/if}
            {/each}
          </div>
        {/if}

        <div class="cleanup-notice">
          <div><strong>Pulizia e quarantena non disponibili</strong><p>Puoi consultare e selezionare i risultati; nessuna azione sui file verrà simulata o eseguita.</p></div>
          <button type="button" disabled title="Funzionalità non ancora disponibile">Rivedi selezione</button>
        </div>
      </section>
    {:else if progress?.status === 'complete'}
      <section class="empty-results">
        <div class="empty-stamp" aria-hidden="true">✓</div>
        <h2>Nessun elemento da segnalare</h2>
        <p>La scansione è terminata e non ha trovato file classificati nelle cartelle selezionate.</p>
      </section>
    {:else}
      <section class="welcome-empty">
        <div class="empty-illustration" aria-hidden="true">⌕</div>
        <div><h2>Pronti a indagare?</h2><p>Scegli le cartelle e avvia una scansione. I grafici e i risultati appariranno qui solo dopo una scansione reale.</p></div>
      </section>
    {/if}
    <footer>HoarderFinder · scansione locale, nessuna eliminazione automatica</footer>
  </section>
</main>

<style>
  :global(*) { box-sizing: border-box; }
  :global(body) { margin: 0; background: #f3f1e9; color: #242a25; font: 14px/1.5 Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
  :global(button), :global(input) { font: inherit; }
  :global(button:focus-visible), :global(input:focus-visible) { outline: 3px solid #d89c43; outline-offset: 2px; }
  .topbar { height: 66px; padding: 0 30px; background: #202521; color: #f8f2e3; display: flex; align-items: center; justify-content: space-between; border-bottom: 3px solid #ba6f43; }
  .brand { display: flex; align-items: center; gap: 10px; font-size: 1.05rem; font-weight: 800; letter-spacing: -.03em; }
  .brand-mark { width: 43px; height: 43px; }
  .brand-accent { color: #e0a757; }
  .topbar-meta { color: #c4c6b7; font-size: .68rem; font-weight: 800; letter-spacing: .16em; display: flex; align-items: center; gap: 9px; }
  .live-dot { width: 8px; height: 8px; border-radius: 50%; background: #83a76f; box-shadow: 0 0 0 4px #83a76f24; }
  .layout { display: grid; grid-template-columns: minmax(255px, 300px) minmax(0, 1fr); min-height: calc(100vh - 66px); max-width: 1680px; margin: auto; }
  .sidebar { background: #e9e7dd; border-right: 1px solid #d5d2c7; padding: 25px 20px 20px; display: flex; flex-direction: column; min-width: 0; }
  .section-title { display: flex; align-items: center; gap: 10px; }
  .section-title h2 { margin: 0; font-size: 1.08rem; }
  .step { color: #ad6743; font-size: .72rem; font-weight: 850; letter-spacing: .08em; }
  .muted { color: #73766c; }
  .small { font-size: .8rem; }
  .device-label { display: flex; align-items: center; gap: 9px; margin: 20px 0 9px; padding: 10px 11px; background: #f4f2e9; border: 1px solid #d8d5ca; border-radius: 7px; font-weight: 750; font-size: .84rem; overflow-wrap: anywhere; }
  .device-icon { color: #ad6743; font-size: 1rem; }
  .directory-tree { min-height: 84px; max-height: 350px; overflow: auto; border: 1px solid #d8d5ca; border-radius: 7px; background: #f4f2e9; padding: 5px 0; }
  .tree-row { display: grid; grid-template-columns: 19px 16px 16px minmax(0,1fr); gap: 5px; align-items: start; padding: 5px 7px 5px calc(7px + var(--depth) * 14px); }
  .tree-row:hover, .path-group-heading:hover { background: #e9e5d8; }
  .tree-toggle { width: 19px; height: 20px; padding: 0; border: 0; border-radius: 3px; background: transparent; color: #696c62; font-weight: 800; cursor: pointer; }
  input[type="checkbox"] { width: 15px; height: 15px; accent-color: #b96c43; margin: 2px 0 0; cursor: pointer; }
  .folder-icon { color: #bd8644; line-height: 1.15; }
  .tree-path, .selected-root span, .item-path, .group-path, .progress-panel p { min-width: 0; overflow-wrap: anywhere; word-break: break-word; }
  .tree-path { font-size: .76rem; line-height: 1.35; }
  .tree-empty { margin: 0; padding: 2px 8px 7px calc(22px + var(--depth) * 14px); color: #85867d; font-size: .7rem; }
  .error { color: #a63e35; }
  .manual-path { margin-top: 17px; }
  .manual-path label { display: block; font-size: .78rem; font-weight: 750; margin-bottom: 6px; }
  .path-input { display: flex; gap: 5px; }
  .path-input input { min-width: 0; width: 100%; padding: 9px; border: 1px solid #c9c7bc; border-radius: 5px; background: #f8f6ef; font-size: .76rem; }
  .icon-button { min-width: 36px; border: 0; border-radius: 5px; background: #354039; color: white; font-size: 1.2rem; cursor: pointer; }
  .icon-button:disabled { opacity: .5; cursor: not-allowed; }
  .selected-roots { margin-top: 17px; }
  .selected-roots h3 { margin: 0 0 7px; display: flex; justify-content: space-between; font-size: .77rem; text-transform: uppercase; letter-spacing: .07em; }
  .selected-roots h3 span { color: #a35b3d; }
  .selected-root { display: flex; align-items: start; justify-content: space-between; gap: 8px; padding: 7px 8px; margin: 5px 0; border-radius: 5px; background: #deddd2; font-size: .75rem; }
  .selected-root button { flex: 0 0 auto; border: 0; padding: 0 3px; background: transparent; color: #715144; font-size: 1.15rem; line-height: 1; cursor: pointer; }
  .scan-button { display: flex; justify-content: center; align-items: center; gap: 9px; width: 100%; margin-top: 18px; padding: 12px 10px; border: 0; border-radius: 6px; background: #354039; color: #fff7e7; font-weight: 800; cursor: pointer; box-shadow: 0 3px 0 #202521; }
  .scan-button span { font-size: 1.25rem; line-height: .8; }
  .scan-button:disabled { opacity: .6; cursor: wait; }
  .privacy-note { margin: 11px 0 0; color: #73766c; font-size: .7rem; text-align: center; }
  .privacy-note span { color: #628057; }
  .dashboard { min-width: 0; padding: 25px clamp(20px, 3vw, 46px) 25px; }
  .welcome-row { display: flex; align-items: center; justify-content: space-between; gap: 20px; }
  .eyebrow { margin: 0 0 6px; color: #a26040; font-size: .64rem; font-weight: 850; letter-spacing: .14em; }
  h1 { margin: 0; color: #242a25; font: 800 clamp(1.7rem, 3vw, 2.45rem)/1.07 Georgia, "Times New Roman", serif; letter-spacing: -.04em; }
  .welcome-copy { max-width: 500px; margin: 9px 0 0; color: #73766c; font-size: .86rem; }
  .mascot-card { position: relative; flex: 0 0 190px; width: 190px; height: 144px; border: 1px solid #dcd7ca; border-radius: 9px; background: #ebe5d7; display: flex; align-items: center; justify-content: center; overflow: hidden; }
  .mascot-card svg { width: 166px; height: 125px; overflow: visible; }
  .mascot-caption { position: absolute; right: 7px; bottom: 5px; color: #7c7668; font: italic .68rem Georgia, serif; }
  .search-beam { opacity: .18; }
  .searching .magnifier { transform-origin: 187px 118px; animation: search-sweep .9s ease-in-out infinite alternate; }
  .searching .search-beam { animation: beam-pulse 1.2s ease-in-out infinite alternate; }
  @keyframes search-sweep { to { transform: rotate(17deg) translate(2px,-2px); } }
  @keyframes beam-pulse { to { opacity: .7; } }
  .stats-grid { display: grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap: 10px; margin-top: 20px; }
  .stat-card { min-width: 0; padding: 13px 15px 12px; border: 1px solid #dedbd1; border-radius: 7px; background: #fbfaf6; box-shadow: 0 2px 7px #37362b08; }
  .accent-card { border-top: 3px solid #b86c42; padding-top: 11px; }
  .stat-label { display: block; color: #77786e; font-size: .61rem; font-weight: 850; letter-spacing: .1em; }
  .stat-card strong { display: block; margin-top: 6px; font: 800 1.65rem/1.1 Georgia, "Times New Roman", serif; color: #323a33; }
  .stat-card .date-stat { font: 750 .88rem/1.35 ui-sans-serif, system-ui, sans-serif; margin-top: 9px; overflow-wrap: anywhere; }
  .stat-foot { display: block; margin-top: 5px; color: #88887e; font-size: .66rem; overflow-wrap: anywhere; }
  .status-strip { display: flex; align-items: center; gap: 9px; margin-top: 10px; padding: 8px 11px; border: 1px solid #d8d6ca; border-radius: 6px; background: #edece3; color: #5e6259; font-size: .73rem; }
  .status-icon { display: grid; place-items: center; flex: 0 0 18px; width: 18px; height: 18px; border-radius: 50%; background: #d7c6a9; color: #73502d; font-weight: 900; }
  .status-icon.admin-ok { background: #ccddc5; color: #43633e; }
  .status-device { margin-left: auto; color: #77786e; overflow-wrap: anywhere; text-align: right; }
  .progress-panel { display: flex; gap: 12px; align-items: center; margin-top: 12px; padding: 13px; border: 1px solid #d4c098; border-radius: 7px; background: #f7eedb; }
  .spinner { flex: 0 0 20px; width: 20px; height: 20px; border: 2px solid #d8bd8c; border-top-color: #ad6743; border-radius: 50%; animation: spin .75s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .progress-panel strong { font-size: .82rem; }
  .progress-panel p { margin: 2px 0 0; color: #716b5d; font-size: .73rem; }
  .progress-state { margin-left: auto; color: #a26040; font-size: .61rem; font-weight: 850; letter-spacing: .1em; }
  .error-banner { padding: 10px 12px; border: 1px solid #e1b4ab; border-radius: 6px; background: #fae9e4; font-size: .78rem; }
  .charts-grid { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 11px; margin-top: 14px; }
  .chart-card { min-width: 0; padding: 14px 15px; border: 1px solid #dedbd1; border-radius: 7px; background: #fbfaf6; }
  .card-heading { display: flex; align-items: start; justify-content: space-between; }
  .card-heading .eyebrow { font-size: .58rem; margin-bottom: 2px; }
  .card-heading h2, .results-header h2 { margin: 0; font: 750 1.15rem/1.2 Georgia, "Times New Roman", serif; }
  .chart-total { color: #817d70; font: 700 .8rem Georgia, serif; }
  .chart-content { display: flex; align-items: center; gap: 17px; margin-top: 11px; min-height: 107px; }
  .pie { display: grid; place-items: center; flex: 0 0 103px; width: 103px; height: 103px; border-radius: 50%; }
  .pie::before { content: ""; grid-area: 1/1; width: 68px; height: 68px; border-radius: 50%; background: #fbfaf6; }
  .pie span { z-index: 1; grid-area: 1/1; text-align: center; font: 800 1.05rem/1.1 Georgia, serif; }
  .pie small { display: block; color: #858176; font: 500 .58rem/1.4 ui-sans-serif,system-ui,sans-serif; }
  .legend { min-width: 0; width: 100%; max-height: 115px; overflow: auto; margin: 0; padding: 0; list-style: none; }
  .legend li { display: grid; grid-template-columns: 9px minmax(0,1fr) auto; align-items: center; gap: 7px; margin: 4px 0; font-size: .69rem; }
  .legend li span:nth-child(2) { overflow-wrap: anywhere; }
  .legend li strong { color: #5b6157; }
  .legend-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--slice); }
  .chart-note { margin: 7px 0 0; color: #848276; font-size: .62rem; }
  .chart-empty { color: #77786e; font-size: .76rem; }
  .results-section { margin-top: 18px; }
  .results-header { display: flex; align-items: end; justify-content: space-between; }
  .results-header .eyebrow { margin-bottom: 3px; font-size: .6rem; }
  .result-count { color: #77786e; font-size: .75rem; }
  .result-toolbar { display: flex; align-items: center; gap: 10px; margin: 10px 0; }
  .searchbox { display: flex; align-items: center; gap: 7px; min-width: 0; flex: 1; padding: 7px 10px; border: 1px solid #d7d4ca; border-radius: 5px; background: #fbfaf6; color: #a26040; }
  .searchbox > span { font-size: 1.15rem; }
  .searchbox input { width: 100%; min-width: 0; border: 0; outline: 0; background: transparent; color: #343a34; font-size: .75rem; }
  .view-switch { display: flex; padding: 3px; border: 1px solid #d7d4ca; border-radius: 5px; background: #e9e7dd; }
  .view-switch button { padding: 5px 9px; border: 0; border-radius: 3px; background: transparent; color: #74756c; font-size: .68rem; cursor: pointer; }
  .view-switch button.active { background: #fbfaf6; color: #343a34; box-shadow: 0 1px 3px #20252120; font-weight: 750; }
  .selection-note { padding: 8px 10px; border-left: 3px solid #b86c42; background: #f5ebd8; color: #675e4e; font-size: .72rem; }
  .result-groups { border: 1px solid #dedbd1; border-radius: 7px; overflow: hidden; background: #fbfaf6; }
  .result-group + .result-group { border-top: 1px solid #dedbd1; }
  .group-heading { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 11px; background: #eeece3; color: #52594f; font-size: .73rem; }
  .group-heading label { display: flex; align-items: center; gap: 8px; font-weight: 800; }
  .group-heading > span { color: #7c7c72; font-size: .68rem; }
  .result-item { display: grid; grid-template-columns: 18px minmax(0,1fr) auto; gap: 9px; align-items: start; padding: 10px 12px; border-top: 1px solid #efede5; }
  .item-check { padding-top: 2px; }
  .item-main { min-width: 0; }
  .item-tags { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
  .safety-tag, .admin-tag { padding: 2px 6px; border-radius: 3px; font-size: .58rem; font-weight: 750; letter-spacing: .02em; }
  .tag-safe { background: #e4ecdd; color: #526d48; }
  .tag-review { background: #f3e5d4; color: #94643b; }
  .admin-tag { background: #f4e3e0; color: #984f44; }
  .item-path { margin: 4px 0 1px; color: #2e352f; font-size: .75rem; font-weight: 700; line-height: 1.35; }
  .item-reason { margin: 0; color: #858176; font-size: .68rem; }
  .item-size { padding-top: 23px; white-space: nowrap; color: #565e54; font-size: .73rem; }
  .path-group-heading { display: grid; grid-template-columns: 19px 16px minmax(0,1fr) auto; align-items: start; gap: 7px; padding: 7px 9px 7px calc(9px + var(--depth) * 14px); border-bottom: 1px solid #efede5; background: #eeece3; }
  .path-group-heading > .tree-toggle { margin-top: -1px; }
  .group-path { color: #52594f; font-size: .71rem; font-weight: 800; }
  .group-count { color: #7c7c72; font-size: .67rem; }
  .path-item { padding-left: calc(12px + var(--depth) * 14px); }
  .empty-state, .empty-results { padding: 20px; text-align: center; color: #77786e; }
  .empty-results { margin-top: 16px; border: 1px solid #dedbd1; border-radius: 7px; background: #fbfaf6; }
  .empty-stamp { display: grid; place-items: center; margin: auto; width: 40px; height: 40px; border-radius: 50%; background: #e4ecdd; color: #526d48; font-weight: 900; }
  .empty-results h2 { margin: 10px 0 3px; color: #323a33; font: 750 1.2rem Georgia, serif; }
  .empty-results p { margin: 0; font-size: .77rem; }
  .welcome-empty { display: flex; align-items: center; gap: 14px; margin-top: 16px; padding: 17px; border: 1px dashed #c9c5b8; border-radius: 7px; background: #f8f6ef; }
  .empty-illustration { display: grid; place-items: center; flex: 0 0 41px; width: 41px; height: 41px; border-radius: 50%; background: #eae2d2; color: #a26040; font-size: 1.6rem; }
  .welcome-empty h2 { margin: 0 0 3px; font: 750 1.1rem Georgia, serif; }
  .welcome-empty p { margin: 0; color: #77786e; font-size: .75rem; }
  .cleanup-notice { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 11px; padding: 11px 12px; border: 1px solid #dfc5b3; border-radius: 6px; background: #f5eae0; }
  .cleanup-notice strong { color: #704d3b; font-size: .75rem; }
  .cleanup-notice p { margin: 2px 0 0; color: #806f61; font-size: .67rem; }
  .cleanup-notice button { flex: 0 0 auto; padding: 7px 9px; border: 1px solid #c7b9aa; border-radius: 4px; background: #e8dfd5; color: #857c72; font-size: .68rem; }
  .cleanup-notice button:disabled { cursor: not-allowed; opacity: .75; }
  footer { margin-top: 22px; color: #929084; font-size: .65rem; text-align: right; }
  @media (max-width: 900px) { .layout { grid-template-columns: 250px minmax(0,1fr); } .dashboard { padding-inline: 20px; } .stats-grid { grid-template-columns: repeat(2,minmax(0,1fr)); } .charts-grid { grid-template-columns: 1fr; } }
  @media (max-width: 650px) {
    .topbar { height: 58px; padding: 0 14px; }
    .topbar-meta { font-size: .57rem; letter-spacing: .1em; }
    .brand-mark { width: 38px; height: 38px; }
    .layout { display: flex; flex-direction: column; }
    .sidebar { border-right: 0; border-bottom: 1px solid #d5d2c7; padding: 17px 15px; }
    .directory-tree { max-height: 220px; }
    .selected-roots { margin-top: 12px; }
    .scan-button { margin-top: 12px; }
    .dashboard { padding: 20px 14px; }
    .welcome-row { align-items: start; gap: 5px; }
    .welcome-copy { font-size: .76rem; max-width: 250px; }
    .mascot-card { flex-basis: 110px; width: 110px; height: 105px; }
    .mascot-card svg { width: 120px; height: 90px; }
    .mascot-caption { font-size: .57rem; }
    .stats-grid { gap: 7px; margin-top: 14px; }
    .stat-card { padding: 10px; }
    .stat-label { font-size: .54rem; }
    .stat-card strong { font-size: 1.35rem; }
    .stat-card .date-stat { font-size: .75rem; }
    .stat-foot { font-size: .6rem; }
    .status-strip { align-items: start; font-size: .68rem; }
    .status-device { max-width: 34%; font-size: .62rem; }
    .charts-grid { gap: 8px; margin-top: 10px; }
    .chart-card { padding: 12px; }
    .chart-content { gap: 12px; }
    .pie { flex-basis: 88px; width: 88px; height: 88px; }
    .pie::before { width: 58px; height: 58px; }
    .legend li { font-size: .65rem; }
    .result-toolbar { flex-wrap: wrap; }
    .searchbox { flex-basis: 100%; }
    .view-switch { margin-left: auto; }
    .item-size { font-size: .67rem; }
    .result-item { grid-template-columns: 17px minmax(0,1fr) auto; gap: 6px; padding-inline: 8px; }
    .path-item { padding-left: calc(8px + var(--depth) * 10px); }
    .path-group-heading { padding-left: calc(7px + var(--depth) * 10px); }
    .cleanup-notice { align-items: start; flex-direction: column; }
    .cleanup-notice button { align-self: end; }
    footer { text-align: center; }
  }
  @media (prefers-reduced-motion: reduce) {
    .searching .magnifier, .searching .search-beam, .spinner { animation: none; }
  }
</style>
