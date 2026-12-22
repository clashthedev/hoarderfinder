<script lang="ts">
  import { onMount } from 'svelte';
  import MascotScene from './MascotScene.svelte';

  type Progress = {
    id: string;
    status: string;
    path: string | null;
    error: string | null;
    scan_id: number | null;
    phase: string | null;
    files_processed: number;
    total_files: number | null;
  };
  type Item = {
    path: string;
    size: number;
    category: string;
    reason: string;
    safety: string;
    hints: string[];
    needs_admin: boolean;
    score: number;
  };
  type QuarantineEntry = { id: string; ts: number; orig: string; size: number };
  type CleanResult = { deleted: string[]; errors: [string, string][]; bytes_moved: number };
  type Directory = { name: string; path: string };
  type HistoryEntry = { id: number; finished: number | null; status: string; item_count: number; item_bytes: number };
  type DirectoryRow = Directory & { depth: number };
  type PathGroup = { path: string; children: PathGroup[]; items: Item[] };
  type ResultRow =
    | { kind: 'directory'; group: PathGroup; depth: number; items: Item[] }
    | { kind: 'item'; item: Item; depth: number };
  type Slice = { label: string; count: number; bytes: number; color: string };

  const fragment = new URLSearchParams(location.hash.slice(1));
  const supplied = fragment.get('token');
  if (supplied) {
    sessionStorage.setItem('hoarderfinder-token', supplied);
    history.replaceState(null, '', location.pathname);
  }
  const token = sessionStorage.getItem('hoarderfinder-token') || '';

  const colors = ['#248a78', '#6b9dc0', '#d3ad6c', '#a294bd', '#b5c6c0', '#9d6d75', '#768b89'];
  const photoExtensions = new Set(['.jpg', '.jpeg', '.png', '.gif', '.webp', '.heic', '.tif', '.tiff', '.bmp', '.avif']);
  const videoExtensions = new Set(['.mp4', '.mov', '.mkv', '.avi', '.webm', '.mpeg', '.mpg', '.m4v']);
  const documentExtensions = new Set(['.pdf', '.doc', '.docx', '.odt', '.rtf', '.txt', '.md', '.xls', '.xlsx', '.ppt', '.pptx', '.csv']);
  const archiveExtensions = new Set(['.zip', '.7z', '.rar', '.tar', '.gz', '.bz2', '.xz', '.iso']);
  const categoryTranslations: Record<string, string> = {
    'Temporary files': 'File temporanei',
    'Large files': 'File di grandi dimensioni',
    'Build/cache artifacts': 'Cache e cartelle di build',
    Duplicates: 'Duplicati',
    'Empty folders': 'Cartelle vuote',
    'Old downloads': 'Download datati',
    'Old logs': 'Log datati',
    'Downloaded installers': 'Programmi di installazione scaricati'
  };

  let system: { device_id: string; is_admin: boolean } | null = null;
  let rootDirectories: Directory[] = [];
  let directoryChildren: Record<string, Directory[]> = {};
  let expandedDirectories = new Set<string>();
  let collapsedGroups = new Set<string>();
  let selectedRoots: string[] = [];
  let selectedItems = new Set<string>();
  let manualPath = '';
  let search = '';
  let groupBy: 'category' | 'type' | 'path' = 'category';
  let browseBusy = '';
  let busy = false;
  let activeScanId: string | null = null;
  let cancelRequested = false;
  let mascotMode: 'scan' | 'doors' = 'doors';
  let progress: Progress | null = null;
  let results: Item[] = [];
  let actionBusy = false;
  let confirming = false;
  let cleanResult: CleanResult | null = null;
  let readOnly: boolean | null = null;
  let quarantine: QuarantineEntry[] = [];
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

  async function refreshQuarantine() {
    quarantine = await (await api('/api/v1/quarantine')).json();
  }

  async function cleanSelected() {
    const paths = [...selectedItems];
    if (!progress || progress.status !== 'complete' || !paths.length ||
        readOnly !== false || actionBusy || busy || !confirming) return;
    actionBusy = true;
    error = '';
    cleanResult = null;
    try {
      const result: CleanResult = await (await api(`/api/v1/scans/${progress.id}/clean`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths, confirmed: true })
      })).json();
      cleanResult = result;
      const deleted = new Set(result.deleted);
      results = results.filter((item) => !deleted.has(item.path));
      selectedItems = new Set([...selectedItems].filter((path) => !deleted.has(path)));
      confirming = false;
      await refreshQuarantine();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Unexpected error';
    } finally {
      actionBusy = false;
    }
  }

  async function restoreItem(entry: QuarantineEntry) {
    if (readOnly !== false || actionBusy ||
        !confirm(`Restore this item to its original location?\n\n${entry.orig}\n\nExisting files will not be overwritten.`)) return;
    actionBusy = true;
    error = '';
    try {
      await api(`/api/v1/quarantine/${encodeURIComponent(entry.id)}/restore`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirmed: true })
      });
      quarantine = quarantine.filter((item) => item.id !== entry.id);
    } catch (e) {
      error = e instanceof Error ? e.message : 'Unexpected error';
    } finally {
      actionBusy = false;
    }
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

  async function loadCleanupState(): Promise<void> {
    try {
      const settings = await (await api('/api/v1/settings')).json();
      readOnly = settings.read_only;
      await refreshQuarantine();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Stato della quarantena non disponibile.';
    }
  }

  onMount(() => {
    if (token) {
      void loadDirectory(null);
      void loadSystem();
      void loadHistory();
      void loadCleanupState();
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
    mascotMode = 'doors';
    error = '';
    progress = null;
    results = [];
    selectedItems = new Set();
    confirming = false;
    cleanResult = null;
    try {
      const response = await api('/api/v1/scans', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ roots: selectedRoots })
      });
      const { id } = await response.json();
      activeScanId = id;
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
      activeScanId = null;
      cancelRequested = false;
    }
  }

  async function cancel(): Promise<void> {
    if (!activeScanId || !busy || cancelRequested) return;
    cancelRequested = true;
    error = '';
    try {
      progress = await (await api(`/api/v1/scans/${activeScanId}/cancel`, { method: 'POST' })).json();
    } catch (e) {
      cancelRequested = false;
      error = e instanceof Error ? e.message : 'Impossibile interrompere la scansione.';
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
  $: categorySlices = makeSlices(filteredResults, (item) => categoryLabel(item.category));
  $: typeSlices = makeSlices(filteredResults.filter((item) => fileType(item) !== null), (item) => fileType(item) || 'Altri file');
  $: directoryRows = flattenDirectories(rootDirectories, directoryChildren, expandedDirectories);
  $: pathRows = flattenGroups(buildPathGroups(filteredResults), collapsedGroups);
  $: categoryGroups = Array.from(new Set(filteredResults.map((item) => item.category))).sort((a, b) => a.localeCompare(b));
  $: typeGroups = Array.from(new Set(filteredResults.map(displayFileType))).sort((a, b) => a.localeCompare(b));

  function displayFileType(item: Item): string {
    return fileType(item) || 'Cartelle e file senza estensione';
  }

  function makeSlices(items: Item[], labelFor: (item: Item) => string): Slice[] {
    const totals = new Map<string, { count: number; bytes: number }>();
    for (const item of items) {
      const label = labelFor(item);
      const current = totals.get(label) || { count: 0, bytes: 0 };
      current.count += 1;
      current.bytes += item.size;
      totals.set(label, current);
    }
    return [...totals.entries()]
      .sort((a, b) => b[1].bytes - a[1].bytes || b[1].count - a[1].count || a[0].localeCompare(b[0]))
      .map(([label, total], index) => ({ label, ...total, color: colors[index % colors.length] }));
  }

  function pieBackground(slices: Slice[]): string {
    const totalBytes = slices.reduce((sum, slice) => sum + slice.bytes, 0);
    const total = totalBytes || slices.reduce((sum, slice) => sum + slice.count, 0);
    if (!total) return '#e7e4dc';
    let cursor = 0;
    const stops = slices.map((slice) => {
      const start = cursor;
      cursor += ((totalBytes ? slice.bytes : slice.count) / total) * 100;
      return `${slice.color} ${start}% ${cursor}%`;
    });
    return `conic-gradient(${stops.join(', ')})`;
  }

  function slicePercent(slices: Slice[], slice: Slice): number {
    const totalBytes = slices.reduce((sum, entry) => sum + entry.bytes, 0);
    const total = totalBytes || slices.reduce((sum, entry) => sum + entry.count, 0);
    return total ? Math.round(((totalBytes ? slice.bytes : slice.count) / total) * 100) : 0;
  }

  function fileName(path: string): string {
    return path.split(/[\\/]/).pop() || path;
  }

  function categoryLabel(category: string): string {
    return categoryTranslations[category] || category;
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
  <meta name="theme-color" content="#f5f7f9" />
</svelte:head>

<header class="topbar">
  <div class="brand">
    <span class="brand-mark" aria-hidden="true"><svg width="26" height="26" viewBox="0 0 32 32"><path d="M5 11 4 4l7 3m16 4 1-7-7 3" fill="#b9c9bd" stroke="#234b40" stroke-width="1.5"/><ellipse cx="16" cy="14" rx="11" ry="9" fill="#c6d5c8"/><rect x="6" y="10" width="9" height="5" rx="2" fill="#172427"/><rect x="17" y="10" width="9" height="5" rx="2" fill="#172427"/><path d="M15 12h2" stroke="#172427" stroke-width="2"/><ellipse cx="16" cy="17" rx="5" ry="3" fill="#f3f1df"/><path d="m14 16 2-1 2 1-2 2z" fill="#243630"/><path d="M8 30v-6l4-3h8l4 3v6" fill="#182229"/><path d="m13 21 3 6 3-6" fill="#fff"/><path d="m16 22 2 2-2 5-2-5z" fill="#58a991"/></svg></span>
    <span>Hoarder<span class="brand-accent">Finder</span></span>
  </div>
  <nav class="topnav" aria-label="Navigazione"><span class="active">Panoramica</span></nav>
  <div class="topbar-meta"><span class="live-dot"></span> MODALITÀ LOCALE</div>
</header>

<main class="layout">
  <aside class="sidebar" aria-label="Selezione cartelle">
    <div class="side-heading"><h2>Percorsi</h2><span>{selectedRoots.length} selezionati</span></div>
    <p class="hint">Scegli le cartelle da includere nella scansione.</p>

    <div class="side-label">Questo dispositivo · {system?.device_id || 'locale'}</div>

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
          <span class="tree-path" title={directory.path}>{directory.name || directory.path}</span>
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

    <div class="side-note"><strong>ⓘ Controlli tu cosa scansionare</strong>Puoi scegliere più cartelle o inserire un percorso completo.</div>
    <p class="privacy-note"><span aria-hidden="true">⌑</span> La scansione non modifica né elimina i file.</p>
  </aside>

  <section class="dashboard">
    <div class="welcome-row">
      <div class="heading">
        <div><h1>Analisi dello spazio</h1><p>Seleziona i percorsi, avvia la scansione ed esplora i risultati.</p></div>
        <div class="heading-actions">
          {#if busy}
            <button type="button" class="btn danger" on:click={cancel} disabled={cancelRequested}>
              {cancelRequested ? 'Interruzione…' : 'Interrompi scansione'}
            </button>
          {:else}
            <button type="button" class="btn primary" on:click={start} disabled={!token}>
              <span aria-hidden="true">⌕</span> Avvia scansione
            </button>
          {/if}
        </div>
      </div>
      <div class="paths">
        <div class="paths-title"><strong>{selectedRoots.length || 'Predefiniti'}</strong><span>{selectedRoots.length ? 'percorsi selezionati' : 'percorsi configurati'}</span></div>
        <div class="chips">
          {#if selectedRoots.length}
            {#each selectedRoots as path (path)}
              <span class="chip"><span aria-hidden="true">▰</span><span>{path}</span><button type="button" aria-label={`Rimuovi ${path}`} on:click={() => toggleRoot(path)}>×</button></span>
            {/each}
          {:else}
            <span class="chip default-chip">Verranno usate le cartelle predefinite disponibili.</span>
          {/if}
        </div>
      </div>
      <div class="mascot-card" aria-label="Anteprima delle animazioni del detective HoarderFinder">
        <div class="mascot-scene">
          <MascotScene mode={mascotMode} />
        </div>
        <div class="mascot-copy">
          <div class="mascot-eyebrow">Detective HoarderFinder</div>
          <h2>{mascotMode === 'scan' ? 'Il detective è sulle tracce dei file' : 'Una porta dopo l’altra'}</h2>
          <p>{mascotMode === 'scan' ? 'La scansione inventaria i percorsi selezionati e analizza i candidati senza modificare i file.' : 'Il procione corre sul posto e apre le porte in un corridoio infinito. Solo un’anteprima: nessun file viene modificato.'}</p>
        </div>
        <div class="mascot-buttons" role="group" aria-label="Animazione della mascotte">
          <button type="button" aria-pressed={mascotMode === 'scan'} on:click={() => mascotMode = 'scan'}>⌕ Ricerca</button>
          <button type="button" aria-pressed={mascotMode === 'doors'} on:click={() => mascotMode = 'doors'}>✦ Porte · demo</button>
        </div>
      </div>
    </div>

    <div class="stats-grid" aria-label="Riepilogo scansione">
      <article class="stat-card">
        <span class="stat-label"><span class="stat-icon" aria-hidden="true">▤</span> ELEMENTI TROVATI</span>
        <strong>{results.length}</strong>
        <span class="stat-foot">nella scansione più recente</span>
      </article>
      <article class="stat-card accent-card">
        <span class="stat-label"><span class="stat-icon blue" aria-hidden="true">◫</span> SPAZIO POTENZIALE</span>
        <strong>{size(totalBytes)}</strong>
        <span class="stat-foot">dimensione degli elementi trovati</span>
      </article>
      <article class="stat-card">
        <span class="stat-label"><span class="stat-icon amber" aria-hidden="true">◉</span> DA ESAMINARE</span>
        <strong>{reviewCount}</strong>
        <span class="stat-foot">classificati con cautela</span>
      </article>
      <article class="stat-card">
        <span class="stat-label"><span class="stat-icon purple" aria-hidden="true">◷</span> ULTIMA SCANSIONE</span>
        <strong class="date-stat">{date(latestScan?.finished)}</strong>
        <span class="stat-foot">{latestScan ? `${latestScan.item_count} ${latestScan.item_count === 1 ? 'elemento registrato' : 'elementi registrati'}` : 'Nessuna scansione registrata'}</span>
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
        <div class="progress-copy">
          <strong>{progress.phase === 'hashing' ? 'Verifica dei candidati duplicati' : 'Inventario delle cartelle'}</strong>
          <p>{progress.path || 'Preparazione della scansione…'}</p>
          <small>
            {#if progress.phase === 'hashing' && progress.total_files !== null}
              {progress.files_processed} / {progress.total_files} prefissi letti per i candidati duplicati
            {:else}
              {progress.files_processed} {progress.files_processed === 1 ? 'file inventariato' : 'file inventariati'} · totale non stimabile senza una scansione preliminare
            {/if}
            · Tempo residuo non stimabile con affidabilità
          </small>
        </div>
        {#if !cancelRequested}<button type="button" class="btn danger" on:click={cancel}>Interrompi</button>{/if}
        <span class="progress-state">{cancelRequested ? 'ARRESTO IN CORSO' : 'IN CORSO'}</span>
      </div>
    {/if}
    {#if progress?.status === 'cancelled' && results.length > 0}
      <div class="partial-result-note" role="status">Scansione interrotta · {results.length} {results.length === 1 ? 'risultato parziale raccolto' : 'risultati parziali raccolti'} fino all’interruzione.</div>
    {/if}
    {#if error}<p class="error error-banner" role="alert">{error}</p>{/if}

    {#if results.length > 0}
      <div class="charts-grid">
        <article class="chart-card">
          <div class="card-heading"><div><p class="eyebrow">PER SPAZIO OCCUPATO</p><h2>Categorie di pulizia</h2></div><span class="chart-total">{size(totalBytes)}</span></div>
          {#if categorySlices.length}
            <div class="chart-content">
              <div class="pie" style={`background:${pieBackground(categorySlices)}`} role="img" aria-label="Distribuzione per categoria">
                <span>{size(categorySlices.reduce((sum, slice) => sum + slice.bytes, 0))}<small>in esame</small></span>
              </div>
              <ul class="legend">
                {#each categorySlices as slice (slice.label)}
                  <li><span class="legend-dot" style={`--slice:${slice.color}`}></span><span>{slice.label}</span><strong>{slicePercent(categorySlices, slice)}%</strong></li>
                {/each}
              </ul>
            </div>
          {:else}<p class="chart-empty">Nessun dato di categoria disponibile.</p>{/if}
        </article>
        <article class="chart-card">
          <div class="card-heading"><div><p class="eyebrow">PER SPAZIO OCCUPATO</p><h2>Tipologie di file</h2></div><span class="chart-total">{size(typeSlices.reduce((sum, slice) => sum + slice.bytes, 0))}</span></div>
          {#if typeSlices.length}
            <div class="chart-content">
              <div class="pie" style={`background:${pieBackground(typeSlices)}`} role="img" aria-label="Distribuzione per tipologia di file">
                <span>{size(typeSlices.reduce((sum, slice) => sum + slice.bytes, 0))}<small>file</small></span>
              </div>
              <ul class="legend">
                {#each typeSlices as slice (slice.label)}
                  <li><span class="legend-dot" style={`--slice:${slice.color}`}></span><span>{slice.label}</span><strong>{slicePercent(typeSlices, slice)}%</strong></li>
                {/each}
              </ul>
            </div>
            <p class="chart-note">Tipologia ricavata dall’estensione; cartelle e file senza estensione sono esclusi.</p>
          {:else}<p class="chart-empty">Nessun file classificabile per tipologia.</p>{/if}
        </article>
      </div>

      <section class="results-section" aria-labelledby="results-title">
        <div class="results-header">
          <div><p class="eyebrow">RISULTATI DELLA SCANSIONE</p><h2 id="results-title">Elementi da rivedere</h2></div>
          <span class="result-count">{filteredResults.length} / {results.length}</span>
        </div>
        <div class="result-toolbar">
          <label class="searchbox">
            <span aria-hidden="true">⌕</span>
            <input aria-label="Cerca nei risultati" bind:value={search} placeholder="Cerca nome, percorso o categoria…" />
          </label>
          <label class="group-select">Raggruppa per
            <select class="select" bind:value={groupBy} aria-label="Raggruppa i risultati">
              <option value="category">Categoria</option>
              <option value="type">Tipo di file</option>
              <option value="path">Percorso</option>
            </select>
          </label>
        </div>

        {#if selectedItems.size}
          <div class="selection-note" role="status">{selectedItems.size} elementi selezionati per la revisione.</div>
          <div class="cleanup-actions">
            <button type="button" class="btn primary" disabled={readOnly !== false || actionBusy || busy || confirming || progress?.status !== 'complete'} on:click={() => confirming = true}>
              Sposta in quarantena
            </button>
            <button type="button" class="btn" disabled={actionBusy || busy || confirming} on:click={() => selectedItems = new Set()}>
              Deseleziona
            </button>
          </div>
        {/if}
        {#if readOnly === true}
          <div class="cleanup-notice" role="status">
            <div><strong>Modalità sola lettura</strong><p>Puoi consultare i risultati, ma non spostare o ripristinare file.</p></div>
          </div>
        {/if}
        {#if confirming}
          <section class="confirmation-panel" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
            <h3 id="confirm-title">Conferma lo spostamento in quarantena</h3>
            <p>Sposterai {selectedItems.size} elementi selezionati. Potrai ripristinarli dalla quarantena.</p>
            <ul>{#each [...selectedItems] as path (path)}<li class="path-sub">{path}</li>{/each}</ul>
            <div class="cleanup-actions">
              <button type="button" class="btn danger" disabled={actionBusy} on:click={cleanSelected}>
                {actionBusy ? 'Spostamento…' : 'Conferma e sposta'}
              </button>
              <button type="button" class="btn" disabled={actionBusy} on:click={() => confirming = false}>Annulla</button>
            </div>
          </section>
        {/if}

        {#if filteredResults.length === 0}
          <p class="empty-state">{results.length ? 'Nessun risultato corrisponde alla ricerca.' : 'La scansione è completa: nessun elemento classificato.'}</p>
        {:else}
          <div class="table-wrap">
            <table class="results-table">
              <thead><tr><th class="col-name">Nome / percorso</th><th class="col-size">Dimensione</th><th class="col-risk">Valutazione</th><th class="col-reason">Motivo</th><th class="col-admin">Accesso</th></tr></thead>
              {#if groupBy === 'category'}
                {#each categoryGroups as category (category)}
                  {@const groupItems = filteredResults.filter((item) => item.category === category)}
                  <tbody>
                    <tr class="group-row">
                      <td><div class="name"><input type="checkbox" checked={allSelected(groupItems)} disabled={readOnly !== false || actionBusy || busy || confirming} on:change={() => toggleItems(groupItems)} aria-label={`Seleziona tutti gli elementi di ${categoryLabel(category)}`} /><span class="group-title">{categoryLabel(category)}<span class="count">· {groupItems.length} {groupItems.length === 1 ? 'elemento' : 'elementi'}</span></span></div></td>
                      <td>{size(groupItems.reduce((sum, item) => sum + item.size, 0))}</td><td></td><td></td><td></td>
                    </tr>
                    {#each groupItems as item (item.path)}
                      <tr>
                        <td><div class="name"><input type="checkbox" checked={selectedItems.has(item.path)} disabled={readOnly !== false || actionBusy || busy || confirming} on:change={() => toggleItem(item.path)} aria-label={`Seleziona ${item.path}`} /><span class="file-icon">▧</span><span class="file-detail"><strong>{fileName(item.path)}</strong><span class="path-sub">{item.path}</span></span></div></td>
                        <td>{size(item.size)}</td>
                        <td><span class:safe={item.safety === 'safe'} class="badge">{item.safety === 'safe' ? 'Più sicuro' : 'Da esaminare'}</span></td>
                        <td>{item.reason}</td><td>{item.needs_admin ? 'Amministratore' : 'Disponibile'}</td>
                      </tr>
                    {/each}
                  </tbody>
                {/each}
              {:else if groupBy === 'type'}
                {#each typeGroups as typeGroup (typeGroup)}
                  {@const groupItems = filteredResults.filter((item) => displayFileType(item) === typeGroup)}
                  <tbody>
                    <tr class="group-row">
                      <td><div class="name"><input type="checkbox" checked={allSelected(groupItems)} disabled={readOnly !== false || actionBusy || busy || confirming} on:change={() => toggleItems(groupItems)} aria-label={`Seleziona tutti gli elementi di ${typeGroup}`} /><span class="group-title">{typeGroup}<span class="count">· {groupItems.length} {groupItems.length === 1 ? 'elemento' : 'elementi'}</span></span></div></td>
                      <td>{size(groupItems.reduce((sum, item) => sum + item.size, 0))}</td><td></td><td></td><td></td>
                    </tr>
                    {#each groupItems as item (item.path)}
                      <tr>
                        <td><div class="name"><input type="checkbox" checked={selectedItems.has(item.path)} disabled={readOnly !== false || actionBusy || busy || confirming} on:change={() => toggleItem(item.path)} aria-label={`Seleziona ${item.path}`} /><span class="file-icon">▧</span><span class="file-detail"><strong>{fileName(item.path)}</strong><span class="path-sub">{item.path}</span></span></div></td>
                        <td>{size(item.size)}</td>
                        <td><span class:safe={item.safety === 'safe'} class="badge">{item.safety === 'safe' ? 'Più sicuro' : 'Da esaminare'}</span></td>
                        <td>{item.reason}</td><td>{item.needs_admin ? 'Amministratore' : 'Disponibile'}</td>
                      </tr>
                    {/each}
                  </tbody>
                {/each}
              {:else}
                <tbody>
                  {#each pathRows as row}
                    {#if row.kind === 'directory'}
                      <tr class="group-row path-group">
                        <td colspan="5"><div class="name path-name" style={`--depth:${row.depth}`}>
                          <button type="button" class="tree-toggle" aria-label={`Comprimi o espandi ${row.group.path}`} aria-expanded={!collapsedGroups.has(row.group.path)} on:click={() => toggleGroup(row.group)}>{collapsedGroups.has(row.group.path) ? '▸' : '▾'}</button>
                          <input type="checkbox" checked={allSelected(row.items)} disabled={readOnly !== false || actionBusy || busy || confirming} on:change={() => toggleItems(row.items)} aria-label={`Seleziona tutti gli elementi in ${row.group.path}`} />
                          <span class="group-title">{row.group.path}<span class="count">· {row.items.length} {row.items.length === 1 ? 'elemento' : 'elementi'}</span></span>
                        </div></td>
                      </tr>
                    {:else}
                      <tr>
                        <td><div class="name path-name" style={`--depth:${row.depth + 1}`}><input type="checkbox" checked={selectedItems.has(row.item.path)} disabled={readOnly !== false || actionBusy || busy || confirming} on:change={() => toggleItem(row.item.path)} aria-label={`Seleziona ${row.item.path}`} /><span class="file-icon">▧</span><span class="file-detail"><strong>{fileName(row.item.path)}</strong><span class="path-sub">{row.item.path}</span></span></div></td>
                        <td>{size(row.item.size)}</td>
                        <td><span class:safe={row.item.safety === 'safe'} class="badge">{row.item.safety === 'safe' ? 'Più sicuro' : 'Da esaminare'}</span></td>
                        <td>{row.item.category} · {row.item.reason}</td><td>{row.item.needs_admin ? 'Amministratore' : 'Disponibile'}</td>
                      </tr>
                    {/if}
                  {/each}
                </tbody>
              {/if}
            </table>
          </div>
        {/if}

        <div class="results-foot"><span>Mostrati <strong>{filteredResults.length} {filteredResults.length === 1 ? 'elemento' : 'elementi'}</strong></span><span>·</span><span><strong>{selectedItems.size} selezionati</strong></span><span class="spacer"></span><span>I file vengono spostati solo dopo conferma.</span></div>
      </section>
    {:else if progress?.status === 'complete'}
      <section class="empty-results">
        <div class="empty-stamp" aria-hidden="true">✓</div>
        <h2>Nessun elemento da segnalare</h2>
        <p>La scansione è terminata e non ha trovato file classificati nelle cartelle selezionate.</p>
      </section>
    {:else if progress?.status === 'cancelled'}
      <section class="empty-results">
        <div class="empty-stamp" aria-hidden="true">↗</div>
        <h2>Scansione interrotta</h2>
        <p>Non sono stati acquisiti candidati prima dell’interruzione. Puoi riavviare la scansione quando vuoi.</p>
      </section>
    {:else}
      <section class="welcome-empty">
        <div class="empty-illustration" aria-hidden="true">⌕</div>
        <div><h2>Pronti a indagare?</h2><p>Scegli le cartelle e avvia una scansione. I grafici e i risultati appariranno qui solo dopo una scansione reale.</p></div>
      </section>
    {/if}

    <section class="results-section quarantine-panel" aria-labelledby="quarantine-title">
      <div class="results-header">
        <div><p class="eyebrow">RECUPERO FILE</p><h2 id="quarantine-title">Quarantena</h2></div>
        <span class="result-count">{quarantine.length} elementi</span>
      </div>
      {#if cleanResult}
        <div class="notice" role="status">
          Spostati in quarantena {cleanResult.deleted.length} elementi ({size(cleanResult.bytes_moved)}).
          {#if cleanResult.errors.length}
            <p>Alcuni elementi non sono stati spostati:</p>
            <ul>{#each cleanResult.errors as [path, message]}<li><strong>{path}</strong>: {message}</li>{/each}</ul>
          {/if}
        </div>
      {/if}
      {#if quarantine.length === 0}
        <p class="empty-state">Nessun elemento in quarantena.</p>
      {:else}
        {#each quarantine as entry (entry.id)}
          <article class="quarantine-item">
            <div><strong>{size(entry.size)}</strong><p class="path-sub">{entry.orig}</p><p class="path-sub">Spostato il {date(entry.ts)}</p></div>
            <button type="button" class="btn" disabled={readOnly !== false || actionBusy || busy || confirming} on:click={() => restoreItem(entry)}>
              {actionBusy ? 'Ripristino…' : 'Ripristina'}
            </button>
          </article>
        {/each}
      {/if}
    </section>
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
  .mascot-caption { position: absolute; right: 7px; bottom: 5px; color: #7c7668; font: italic .68rem Georgia, serif; }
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
    .spinner { animation: none; }
  }
  :global(:root) { font-family: Inter, "Segoe UI", system-ui, sans-serif; color: #202b39; font-size: 13px; font-synthesis: none; }
  :global(body) { background: #f2f4f7; color: #202b39; font: 13px/1.45 Inter, "Segoe UI", system-ui, sans-serif; }
  :global(button), :global(input), :global(select) { font: inherit; }
  :global(button:focus-visible), :global(input:focus-visible), :global(select:focus-visible) { outline: 3px solid #68b7a4; outline-offset: 2px; }
  .topbar { height: 58px; padding: 0 22px; background: #fff; color: #1b2935; border-bottom: 1px solid #e1e6eb; }
  .brand { gap: 9px; font-size: 15px; letter-spacing: -.03em; }
  .brand-mark { display: grid; place-items: center; width: 28px; height: 28px; border-radius: 8px; background: #157c70; color: #fff; font-size: 22px; line-height: 1; }
  .brand-accent { color: inherit; }
  .topnav { display: flex; align-self: stretch; margin-left: 26px; color: #176e64; font-size: 12px; font-weight: 650; }
  .topnav span { position: relative; display: flex; align-items: center; padding: 0 6px; }
  .topnav .active::after { position: absolute; right: 0; bottom: 0; left: 0; height: 2px; background: #178577; content: ""; }
  .topbar-meta { margin-left: auto; color: #4e6f61; font-size: 11px; font-weight: 600; letter-spacing: 0; }
  .live-dot { width: 7px; height: 7px; background: #35aa7c; box-shadow: none; }
  .layout { grid-template-columns: 252px minmax(0,1fr); min-height: calc(100vh - 58px); max-width: 1800px; background: #f5f7f9; box-shadow: 0 10px 60px #25384a12; }
  .sidebar { min-width: 0; padding: 21px 16px; background: #fff; border-right: 1px solid #e1e6eb; }
  .side-heading { display: flex; align-items: center; justify-content: space-between; margin-bottom: 5px; }
  .side-heading h2 { margin: 0; font-size: 13px; }
  .side-heading span, .hint { color: #87929f; font-size: 11px; }
  .hint { margin: 0 0 17px; line-height: 1.55; }
  .side-label { margin: 16px 4px 8px; color: #9aa5b0; font-size: 10px; font-weight: 750; letter-spacing: .08em; text-transform: uppercase; }
  .directory-tree { min-height: 50px; max-height: min(42vh, 430px); padding: 4px 0; border: 0; border-radius: 0; background: #fff; }
  .tree-row { grid-template-columns: 18px 15px 14px minmax(0,1fr); gap: 5px; align-items: center; padding-top: 5px; padding-bottom: 5px; }
  .tree-row:hover { background: #f5f8f7; }
  .tree-path { color: #576676; font-size: 11px; line-height: 1.35; }
  .tree-toggle { color: #a5afb8; }
  input[type="checkbox"] { width: 14px; height: 14px; accent-color: #178577; }
  .folder-icon { color: #9aaeba; font-size: 13px; }
  .manual-path { margin-top: 14px; }
  .manual-path label { color: #52636d; font-size: 11px; }
  .path-input input { padding: 8px; border-color: #cbd6da; border-radius: 6px; background: #fff; font-size: 11px; }
  .icon-button { min-width: 34px; background: #167f71; }
  .selected-roots { display: none; }
  .side-note { margin-top: 20px; padding: 12px; border: 1px solid #edf1f3; border-radius: 7px; background: #f7f9fa; color: #82909b; font-size: 11px; line-height: 1.5; }
  .side-note strong { display: block; margin-bottom: 3px; color: #52636d; }
  .privacy-note { margin: auto 0 0; padding-top: 18px; color: #82909b; font-size: 10px; text-align: left; }
  .dashboard { min-width: 0; padding: 21px 26px 28px; }
  .welcome-row { display: grid; grid-template-columns: minmax(0,1fr); justify-content: stretch; gap: 11px; align-items: stretch; margin-bottom: 12px; }
  .heading { display: flex; align-items: center; justify-content: space-between; gap: 20px; margin-bottom: 2px; }
  .heading h1 { margin: 0 0 3px; color: #253644; font: 750 20px/1.2 Inter, "Segoe UI", system-ui, sans-serif; letter-spacing: -.035em; }
  .heading p { margin: 0; color: #8a96a2; font-size: 11px; }
  .heading-actions { display: flex; align-items: center; gap: 8px; }
  .btn { height: 33px; padding: 0 12px; border: 1px solid #dfe5e9; border-radius: 6px; background: #fff; color: #5a6876; font-size: 11px; font-weight: 650; white-space: nowrap; cursor: pointer; }
  .btn.primary { padding: 0 16px; border-color: #167f71; background: #167f71; color: #fff; }
  .btn.danger { border-color: #cf8b7c; background: #fff7f5; color: #a34a3d; }
  .btn:disabled { opacity: .6; cursor: wait; }
  .paths { display: flex; align-items: center; gap: 10px; margin: 0; padding: 12px 14px; border: 1px solid #e3e8ec; border-radius: 8px; background: #fff; }
  .paths-title { flex: none; padding-right: 12px; border-right: 1px solid #e8edef; }
  .paths-title strong, .paths-title span { display: block; }
  .paths-title strong { color: #344853; font-size: 11px; }
  .paths-title span { color: #97a2ad; font-size: 10px; }
  .chips { display: flex; flex: 1; flex-wrap: wrap; gap: 6px; min-width: 0; }
  .chip { display: flex; align-items: center; gap: 6px; min-width: 0; max-width: 100%; padding: 5px 7px; border: 1px solid #e3eeeb; border-radius: 5px; background: #f5f8f7; color: #526b65; font-size: 10px; }
  .chip > span:nth-child(2) { overflow-wrap: anywhere; }
  .chip button { flex: none; padding: 0 2px; border: 0; background: transparent; color: #829790; cursor: pointer; }
  .default-chip { border-color: transparent; background: transparent; color: #82909b; }
  .mascot-card { display: grid; grid-template-columns: 230px minmax(0,1fr) auto; justify-content: stretch; align-items: center; gap: 15px; width: 100%; min-width: 0; height: auto; min-height: 122px; flex: none; margin: 0; overflow: hidden; border: 1px solid #214942; border-radius: 8px; background: #173834; color: #e7f6f1; }
  .mascot-scene { position: relative; width: 230px; height: 122px; overflow: hidden; background: radial-gradient(ellipse at 42% 100%, #3b7868 0%, #224a42 42%, #183833 75%); }
  .mascot-copy { min-width: 0; padding: 10px 0; }
  .mascot-eyebrow { color: #92cabb; font-size: 9px; font-weight: 750; letter-spacing: .11em; text-transform: uppercase; }
  .mascot-copy h2 { margin: 4px 0; color: #fff; font-size: 14px; letter-spacing: -.02em; }
  .mascot-copy p { max-width: 430px; margin: 0; color: #b5d3c8; font-size: 10px; line-height: 1.55; }
  .mascot-buttons { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 5px; min-width: 0; padding: 12px 16px 12px 0; }
  .mascot-buttons button { padding: 6px 9px; border: 1px solid #709a8e; border-radius: 5px; background: #ffffff0b; color: #c2ddd3; font-size: 10px; font-weight: 650; cursor: pointer; }
  .mascot-buttons button[aria-pressed="true"] { border-color: #d7efe5; background: #d7efe5; color: #205d4e; }
  .stats-grid { gap: 10px; margin: 0 0 10px; }
  .stat-card { padding: 13px 15px; border-color: #e3e8ec; border-radius: 8px; background: #fff; box-shadow: none; }
  .accent-card { border-top: 1px solid #e3e8ec; padding-top: 13px; }
  .stat-label { display: flex; align-items: center; gap: 7px; color: #7d8b98; font-size: 10px; letter-spacing: .04em; }
  .stat-icon { display: grid; place-items: center; flex: none; width: 22px; height: 22px; border-radius: 6px; background: #e8f4f1; color: #168272; font-size: 12px; }
  .stat-icon.blue { background: #edf3fa; color: #5485b1; }
  .stat-icon.amber { background: #fcf4e3; color: #b99041; }
  .stat-icon.purple { background: #f2effa; color: #8d7caf; }
  .stat-card strong { margin: 7px 0 1px; color: #253644; font: 750 20px/1.1 Inter, "Segoe UI", system-ui, sans-serif; letter-spacing: -.04em; }
  .stat-card .date-stat { font: 650 12px/1.35 Inter, "Segoe UI", system-ui, sans-serif; }
  .stat-foot { color: #a0aab3; font-size: 10px; }
  .status-strip { gap: 8px; margin-top: 0; padding: 8px 11px; border-color: #e3e8ec; border-radius: 6px; background: #fff; color: #687985; font-size: 10px; }
  .status-icon { background: #faf4e9; color: #7f6a45; }
  .status-icon.admin-ok { background: #e8f4f1; color: #168272; }
  .progress-panel { gap: 12px; margin-top: 10px; padding: 12px; border-color: #d4e7e1; border-radius: 7px; background: #eff8f5; }
  .progress-panel strong { color: #24574e; font-size: 12px; }
  .progress-panel p { margin: 2px 0; color: #526b65; font-size: 10px; }
  .progress-panel small { color: #748a83; font-size: 10px; }
  .progress-copy { min-width: 0; }
  .progress-state { color: #167f71; font-size: 9px; }
  .partial-result-note { margin-top: 10px; padding: 9px 12px; border: 1px solid #ead8b5; border-radius: 6px; background: #fff8e9; color: #795b27; font-size: 11px; font-weight: 650; }
  .error-banner { padding: 10px 12px; border-color: #e1b4ab; border-radius: 6px; background: #fae9e4; font-size: 11px; }
  .charts-grid { gap: 10px; margin-top: 10px; }
  .chart-card { padding: 12px 15px; border-color: #e3e8ec; border-radius: 8px; background: #fff; }
  .card-heading { align-items: baseline; margin-bottom: 10px; }
  .card-heading .eyebrow { margin-bottom: 2px; color: #8997a4; font-size: 9px; }
  .card-heading h2, .results-header h2 { color: #415463; font: 700 13px/1.25 Inter, "Segoe UI", system-ui, sans-serif; }
  .chart-total { color: #9aa7b0; font: 10px Inter, "Segoe UI", system-ui, sans-serif; }
  .chart-content { gap: 16px; min-height: 92px; margin-top: 8px; }
  .pie { flex-basis: 88px; width: 88px; height: 88px; }
  .pie::before { width: 60px; height: 60px; background: #fff; }
  .pie span { color: #344a45; font: 750 11px/1.1 Inter, "Segoe UI", system-ui, sans-serif; }
  .pie small { color: #9aa7b0; font-size: 9px; }
  .legend { max-height: 100px; }
  .legend li { gap: 6px; margin: 5px 0; color: #71818d; font-size: 10px; }
  .legend li strong { color: #526673; font-size: 10px; }
  .legend-dot { width: 7px; height: 7px; border-radius: 2px; }
  .chart-note { color: #9aa7b0; font-size: 9px; }
  .results-section { margin-top: 12px; overflow: hidden; border: 1px solid #e1e7eb; border-radius: 8px; background: #fff; }
  .results-header { align-items: center; gap: 12px; padding: 14px 16px 10px; }
  .results-header .eyebrow { margin-bottom: 2px; color: #8997a4; font-size: 9px; }
  .result-count { color: #97a2ad; font-size: 10px; }
  .result-toolbar { gap: 7px; margin: 0; padding: 0 16px 11px; }
  .searchbox { min-height: 30px; padding: 4px 9px; border-color: #e5eaed; border-radius: 5px; background: #f8fafb; }
  .searchbox input { font-size: 11px; }
  .group-select { display: flex; align-items: center; gap: 7px; color: #7b8994; font-size: 10px; white-space: nowrap; }
  .select { height: 30px; padding: 0 9px; border: 1px solid #e3e9ec; border-radius: 5px; background: #fff; color: #5e6f7a; font-size: 10px; }
  .selection-note { margin: 0 16px 10px; border-left-color: #178577; border-radius: 0 4px 4px 0; background: #eff8f5; color: #526b65; font-size: 10px; }
  .table-wrap { width: 100%; overflow: auto; }
  .results-table { width: 100%; min-width: 740px; border-collapse: collapse; table-layout: fixed; text-align: left; }
  .results-table .col-name { width: 42%; }
  .results-table .col-size { width: 12%; }
  .results-table .col-risk { width: 15%; }
  .results-table .col-reason { width: 22%; }
  .results-table .col-admin { width: 9%; }
  .results-table th { height: 32px; padding: 0 10px; border-top: 1px solid #edf1f3; border-bottom: 1px solid #e8edef; background: #f8fafb; color: #91a0ad; font-size: 9px; font-weight: 700; letter-spacing: .055em; text-transform: uppercase; }
  .results-table th:first-child, .results-table td:first-child { padding-left: 16px; }
  .results-table td { height: auto; padding: 8px 10px; border-bottom: 1px solid #f0f3f5; color: #60707e; font-size: 10px; white-space: normal; overflow-wrap: anywhere; }
  .results-table .name { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .results-table input[type="checkbox"] { flex: none; margin: 0; }
  .file-icon { display: grid; place-items: center; flex: none; width: 21px; height: 23px; border: 1px solid #dbe5e8; border-radius: 4px; background: #f7faf9; color: #90aaa2; font-size: 11px; }
  .file-detail { display: block; min-width: 0; }
  .file-detail strong { display: block; color: #415463; font-size: 10px; font-weight: 650; overflow-wrap: anywhere; }
  .path-sub { display: block; margin-top: 2px; color: #8c9aa4; font-size: 9px; line-height: 1.35; overflow-wrap: anywhere; word-break: break-word; }
  .results-table .group-row td { background: #f7faf9; color: #415950; font-weight: 650; }
  .group-title { color: #276d61; }
  .count { margin-left: 4px; color: #98aaa3; font-size: 9px; font-weight: 500; }
  .badge { display: inline-flex; align-items: center; border-radius: 4px; background: #fff5e3; color: #aa7a2d; font-size: 9px; font-weight: 650; padding: 3px 6px; white-space: nowrap; }
  .badge.safe { background: #eaf6ef; color: #43825c; }
  .path-group .name { min-width: 0; }
  .path-name { padding-left: min(calc(var(--depth) * 18px), 126px); }
  .path-group .group-title { min-width: 0; overflow-wrap: anywhere; }
  .results-foot { display: flex; align-items: center; gap: 10px; padding: 10px 16px; color: #99a5af; font-size: 10px; }
  .results-foot strong { color: #60717e; }
  .results-foot .spacer { flex: 1; }
  .cleanup-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 10px 16px; }
  .confirmation-panel { margin: 10px 16px; padding: 14px; border: 1px solid #e3cda9; border-radius: 7px; background: #fff8eb; }
  .confirmation-panel h3 { margin: 0; color: #5d4a2d; font-size: 13px; }
  .confirmation-panel p { margin: 5px 0; color: #796a50; font-size: 11px; }
  .confirmation-panel ul { max-height: 180px; overflow: auto; margin: 8px 0; padding-left: 18px; }
  .notice { margin: 10px 16px; padding: 11px 13px; border: 1px solid #d5e7db; border-radius: 6px; background: #f0f8f2; color: #42644b; font-size: 11px; overflow-wrap: anywhere; }
  .notice p { margin: 5px 0 0; }
  .notice ul { margin: 5px 0 0; }
  .quarantine-panel { overflow: hidden; border: 1px solid #e1e7eb; border-radius: 8px; background: #fff; }
  .quarantine-item { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 11px 16px; border-top: 1px solid #edf1f3; color: #60707e; font-size: 11px; }
  .quarantine-item > div { min-width: 0; overflow-wrap: anywhere; }
  .quarantine-item .path-sub { margin-top: 4px; }
  .empty-state, .empty-results { padding: 20px; color: #82909b; font-size: 11px; text-align: center; }
  .empty-results { margin: 12px 0 0; border-color: #e3e8ec; border-radius: 8px; background: #fff; }
  .empty-results h2 { color: #344853; }
  .welcome-empty { margin-top: 12px; border-color: #d8e2e4; border-radius: 8px; background: #fff; }
  .welcome-empty h2 { color: #344853; }
  .welcome-empty p { color: #82909b; }
  .cleanup-notice { margin: 0; padding: 10px 16px; border: 0; border-top: 1px solid #e8edef; border-radius: 0; background: #f8fafb; }
  .cleanup-notice strong { color: #52636d; font-size: 10px; }
  .cleanup-notice p { color: #82909b; font-size: 10px; }
  footer { margin-top: 12px; color: #9ca8b1; font-size: 10px; }
  @media (max-width: 1000px) {
    .layout { grid-template-columns: 210px minmax(0,1fr); }
    .sidebar { padding: 18px 12px; }
    .dashboard { padding: 18px; }
    .charts-grid { grid-template-columns: 1fr; }
    .topnav { margin-left: 14px; }
    .topbar-meta { display: none; }
    .mascot-card { grid-template-columns: 180px minmax(0,1fr); }
    .mascot-scene { width: 180px; }
    .mascot-buttons { grid-column: 2; justify-content: flex-start; padding: 0 12px 12px 0; }
    .mascot-scene { grid-row: span 2; height: 100%; min-height: 122px; }
    .mascot-copy { padding-bottom: 0; }
  }
  @media (max-width: 700px) {
    .topbar { height: 54px; padding: 0 14px; }
    .topnav { margin-left: 0; }
    .workspace, .layout { display: block; }
    .layout { min-height: calc(100vh - 54px); }
    .sidebar { min-height: 0; padding: 15px; border-right: 0; border-bottom: 1px solid #e1e6eb; }
    .hint { margin-bottom: 9px; }
    .side-label { margin-top: 9px; }
    .directory-tree { max-height: 220px; }
    .side-note, .privacy-note { display: none; }
    .manual-path { margin-top: 9px; }
    .dashboard { padding: 16px 14px 22px; }
    .heading { align-items: flex-start; gap: 8px; }
    .heading h1 { font-size: 18px; }
    .heading-actions .btn { padding: 0 9px; font-size: 10px; }
    .paths { align-items: flex-start; padding: 10px; }
    .paths-title { min-width: 72px; }
    .mascot-card { grid-template-columns: minmax(0,125px) minmax(0,1fr); gap: 10px; min-height: 118px; }
    .mascot-scene { width: 100%; }
    .mascot-copy { padding: 9px 9px 0 0; }
    .mascot-copy h2 { font-size: 12px; }
    .mascot-copy p { font-size: 9px; }
    .mascot-buttons { grid-column: 2; padding: 0 8px 9px 0; }
    .mascot-buttons button { padding: 5px 7px; font-size: 9px; }
    .stats-grid { gap: 7px; margin-top: 0; }
    .stat-card { padding: 10px; }
    .stat-card strong { font-size: 17px; }
    .stat-label, .stat-foot { font-size: 9px; }
    .status-strip { align-items: flex-start; }
    .charts-grid { gap: 8px; }
    .chart-card { padding: 11px; }
    .results-header { align-items: flex-start; }
    .result-toolbar { flex-wrap: wrap; padding-inline: 10px; }
    .searchbox { flex-basis: 100%; }
    .results-table { min-width: 680px; }
    .path-name { padding-left: min(calc(var(--depth) * 18px), 72px); }
    .path-group .name { max-width: calc(100vw - 70px); }
    .results-foot { flex-wrap: wrap; padding-inline: 10px; }
    .results-foot .spacer { flex: 1 1 100%; }
    footer { text-align: center; }
  }
  @media (max-width: 430px) {
    .topbar-meta { display: none; }
    .heading { flex-direction: column; }
    .heading-actions { align-self: stretch; }
    .heading-actions .btn { width: 100%; }
    .charts-grid { grid-template-columns: 1fr; }
    .legend { grid-template-columns: 1fr; }
  }
  @media (max-width: 300px) {
    .mascot-card { grid-template-columns: minmax(0,1fr); }
    .mascot-scene { grid-row: auto; height: 122px; }
    .mascot-copy { padding: 0 10px; }
    .mascot-buttons { grid-column: 1; padding-left: 10px; }
  }
  @media (prefers-reduced-motion: reduce) {
    .spinner { animation: none !important; }
  }
</style>
