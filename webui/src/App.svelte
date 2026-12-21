<script lang="ts">
  import { onMount } from 'svelte';

  type Progress = { id: string; status: string; path: string | null; error: string | null };
  type Item = { path: string; size: number; category: string; reason: string; safety: string;
    hints: string[]; needs_admin: boolean; score: number };
  type QuarantineEntry = { id: string; ts: number; orig: string; size: number };
  type CleanResult = { deleted: string[]; errors: [string, string][]; bytes_moved: number };

  const fragment = new URLSearchParams(location.hash.slice(1));
  const supplied = fragment.get('token');
  if (supplied) {
    sessionStorage.setItem('hoarderfinder-token', supplied);
    history.replaceState(null, '', location.pathname);
  }
  const token = sessionStorage.getItem('hoarderfinder-token') || '';
  let roots = '';
  let progress: Progress | null = null;
  let results: Item[] = [];
  let busy = false;
  let actionBusy = false;
  let selected: string[] = [];
  let confirming = false;
  let cleanResult: CleanResult | null = null;
  let readOnly: boolean | null = null;
  let quarantine: QuarantineEntry[] = [];
  let error = token ? '' : 'Session token missing. Open the link launched by HoarderFinder.';

  async function api(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    headers.set('Authorization', `Bearer ${token}`);
    const response = await fetch(path, { ...init, headers });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || `Request failed (${response.status})`);
    }
    return response;
  }

  async function refreshQuarantine() {
    quarantine = await (await api('/api/v1/quarantine')).json();
  }

  onMount(async () => {
    if (!token) return;
    try {
      const settings = await (await api('/api/v1/settings')).json();
      readOnly = settings.read_only;
      await refreshQuarantine();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Unexpected error';
    }
  });

  async function quarantineItem(item: Item) {
    if (!progress || readOnly !== false || actionBusy ||
        !confirm(`Move this item to quarantine?\n\n${item.path}\n\nYou can restore it later.`)) return;
    actionBusy = true;
    error = '';
    try {
      await api(`/api/v1/scans/${progress.id}/quarantine`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: item.path, confirmed: true })
      });
      results = results.filter((result) => result.path !== item.path);
      selected = selected.filter((path) => path !== item.path);
      await refreshQuarantine();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Unexpected error';
    } finally {
      actionBusy = false;
    }
  }

  async function cleanSelected() {
    if (!progress || !selected.length || readOnly !== false || actionBusy || busy) return;
    actionBusy = true;
    error = '';
    cleanResult = null;
    try {
      const result: CleanResult = await (await api(`/api/v1/scans/${progress.id}/clean`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths: selected, confirmed: true })
      })).json();
      cleanResult = result;
      const deleted = new Set(result.deleted);
      results = results.filter((item) => !deleted.has(item.path));
      selected = selected.filter((path) => !deleted.has(path));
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

  async function start() {
    busy = true;
    error = '';
    progress = null;
    results = [];
    selected = [];
    confirming = false;
    cleanResult = null;
    try {
      const response = await api('/api/v1/scans', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ roots: roots.split('\n').map((r) => r.trim()).filter(Boolean) })
      });
      const { id } = await response.json();
      const stream = await api(`/api/v1/scans/${id}/events`);
      if (!stream.body) throw new Error('Progress stream unavailable');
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
      if (!progress || progress.status === 'running') throw new Error('Progress stream ended unexpectedly');
      if (progress.status === 'failed') throw new Error(progress.error || 'Scan failed');
      results = await (await api(`/api/v1/scans/${id}/results`)).json();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Unexpected error';
    } finally {
      busy = false;
    }
  }

  function size(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`;
    const units = ['KB', 'MB', 'GB', 'TB'];
    let value = bytes / 1024;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++; }
    return `${value.toFixed(1)} ${units[unit]}`;
  }
</script>

<svelte:head><meta name="description" content="Find files that may be removable." /></svelte:head>

<header><div class="wrap"><span class="brand">HoarderFinder</span><span class="tag">LOCAL SCAN</span></div></header>
<main class="wrap">
  <section class="intro">
    <p class="eyebrow">YOUR SPACE, CLEARER</p>
    <h1>Find room for what matters.</h1>
    <p>Scan folders for files that may be removable. Items are moved only when you confirm.</p>
    {#if readOnly === true}<p>Read-only mode: quarantine and restore are unavailable.</p>{/if}
  </section>
  <section class="card" aria-labelledby="scan-title">
    <h2 id="scan-title">Start a scan</h2>
    <form on:submit|preventDefault={start}>
      <label for="roots">Folders <span>(one path per line)</span></label>
      <textarea id="roots" bind:value={roots} placeholder="Leave blank to use your configured or default folders" disabled={busy || actionBusy || confirming}></textarea>
      <button type="submit" disabled={busy || actionBusy || confirming || !token}>{busy ? 'Scanning…' : 'Start scan'}</button>
    </form>
    {#if progress}<p class="progress" role="status">{progress.status === 'running' ? 'Scanning' : progress.status}: {progress.path || 'Starting…'}</p>{/if}
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  </section>
  {#if progress && progress.status === 'complete'}
    <section class="results" aria-labelledby="results-title">
      <div class="result-heading"><h2 id="results-title">Scan results</h2><span>{results.length} items</span></div>
      {#if cleanResult}
        <div class="notice" role="status">
          Moved {cleanResult.deleted.length} items ({size(cleanResult.bytes_moved)}) to quarantine.
          {#if cleanResult.errors.length}
            <p>Some items could not be moved:</p>
            <ul>{#each cleanResult.errors as [path, message]}<li><strong>{path}</strong>: {message}</li>{/each}</ul>
          {/if}
        </div>
      {/if}
      {#if results.length === 0 && !busy}<p>No removable items remain.</p>{/if}
      {#if results.length}
        <p>Select items to review before moving them to quarantine. Quarantine still uses disk space until purged.</p>
        <button type="button" class="secondary" disabled={busy || actionBusy || confirming || readOnly !== false}
          on:click={() => selected = selected.length === results.length ? [] : results.map((item) => item.path)}>
          {selected.length === results.length ? 'Clear selection' : 'Select all'}
        </button>
      {/if}
      {#each results as item (item.path)}
        <article class="result">
          <div class="result-main">
            <label class="item-label"><input type="checkbox" value={item.path} bind:group={selected}
              disabled={readOnly !== false || actionBusy || busy || confirming} />
              <span><strong>{item.category}</strong><span class="path">{item.path}</span></span>
            </label>
            <p>{item.reason}</p>
            {#if item.hints.length}<p>{item.hints.join('; ')}</p>{/if}
            {#if item.needs_admin}<p>Administrator privileges may be required.</p>{/if}
          </div>
          <div class="meta"><strong>{size(item.size)}</strong><span>{item.safety}</span>
            <button type="button" disabled={readOnly !== false || actionBusy || busy || confirming} on:click={() => quarantineItem(item)}>Quarantine</button>
          </div>
        </article>
      {/each}
      {#if results.length && !confirming}
        <button type="button" disabled={readOnly !== false || actionBusy || busy || !selected.length}
          on:click={() => confirming = true}>Review {selected.length} selected</button>
      {/if}
      {#if confirming}
        <div class="card confirmation" aria-labelledby="confirm-title">
          <h2 id="confirm-title">Confirm quarantine</h2>
          <p>Move these {selected.length} items to quarantine? You can restore them below.</p>
          <ul>{#each selected as path}<li class="path">{path}</li>{/each}</ul>
          <button type="button" disabled={actionBusy} on:click={cleanSelected}>{actionBusy ? 'Moving…' : 'Move to quarantine'}</button>
          <button type="button" class="secondary" disabled={actionBusy} on:click={() => confirming = false}>Cancel</button>
        </div>
      {/if}
    </section>
  {/if}
  <section class="results" aria-labelledby="quarantine-title">
    <div class="result-heading"><h2 id="quarantine-title">Quarantine</h2><span>{quarantine.length} items</span></div>
    {#if quarantine.length === 0}<p>No quarantined items.</p>{/if}
    {#each quarantine as entry (entry.id)}
      <article class="result">
        <div><strong>{size(entry.size)}</strong><p class="path">{entry.orig}</p><p>Quarantined {new Date(entry.ts * 1000).toLocaleString()}</p></div>
        <div class="meta"><button type="button" disabled={readOnly !== false || actionBusy || busy || confirming} on:click={() => restoreItem(entry)}>Restore</button></div>
      </article>
    {/each}
  </section>
</main>

<style>
  :global(*) { box-sizing: border-box; }
  :global(body) { margin: 0; background: #f4f6f2; color: #17352f; font: 16px/1.5 system-ui, sans-serif; }
  .wrap { max-width: 960px; margin: auto; padding: 0 24px; }
  header { background: #183c38; color: white; }
  header .wrap { display: flex; justify-content: space-between; align-items: center; min-height: 68px; }
  .brand { font-weight: 750; font-size: 1.15rem; }
  .tag, .eyebrow { font-size: .72rem; letter-spacing: .14em; font-weight: 750; }
  .tag { color: #b9e6d1; }
  .intro { padding: 42px 0 25px; }
  .eyebrow { color: #418367; }
  h1 { font-size: clamp(2rem, 5vw, 3rem); line-height: 1.1; margin: 10px 0; }
  h2 { font-size: 1.25rem; margin: 0 0 16px; }
  .intro p:last-child, .result p { color: #5a7069; }
  .card { background: white; border: 1px solid #dce5df; border-radius: 14px; padding: 26px; box-shadow: 0 8px 30px #183c380a; }
  label { display: block; font-weight: 650; margin-bottom: 8px; }
  label span { font-weight: 400; color: #5a7069; }
  textarea { width: 100%; min-height: 90px; border: 1px solid #b9ccc1; border-radius: 8px; padding: 12px; font: inherit; resize: vertical; }
  button { background: #1d644f; color: white; border: 0; border-radius: 8px; padding: 12px 22px; font: inherit; font-weight: 700; cursor: pointer; margin-top: 14px; }
  button:disabled { opacity: .6; cursor: not-allowed; }
  .secondary { background: #e4ede7; color: #17352f; }
  .progress, .path { overflow-wrap: anywhere; }
  .item-label { display: flex; align-items: flex-start; gap: 10px; margin: 0; }
  .item-label input { margin-top: 6px; }
  .item-label .path { display: block; font-weight: 400; }
  .result-main { min-width: 0; }
  .notice { background: #e4ede7; padding: 14px; border-radius: 8px; overflow-wrap: anywhere; }
  .confirmation { margin-top: 18px; }
  .confirmation ul { max-height: 240px; overflow: auto; }
  .error { color: #a32626; }
  .results { margin: 32px 0 60px; }
  .result-heading { display: flex; justify-content: space-between; align-items: baseline; }
  .result-heading span, .meta span { color: #5a7069; }
  .result { background: white; border: 1px solid #dce5df; border-radius: 10px; padding: 18px; margin-bottom: 10px; display: flex; justify-content: space-between; gap: 16px; }
  .result p { margin: 5px 0 0; font-size: .9rem; }
  .meta { text-align: right; white-space: nowrap; }
  .meta span { display: block; font-size: .8rem; text-transform: uppercase; }
  @media (max-width: 520px) { .wrap { padding: 0 16px; } .card { padding: 18px; } .result { flex-direction: column; } .meta { text-align: left; } }
</style>
