<script lang="ts">
  type Progress = { id: string; status: string; path: string | null; error: string | null };
  type Item = { path: string; size: number; category: string; reason: string; safety: string };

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

  async function start() {
    busy = true;
    error = '';
    progress = null;
    results = [];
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
    <p>Scan folders for files that may be removable. Nothing is deleted.</p>
  </section>
  <section class="card" aria-labelledby="scan-title">
    <h2 id="scan-title">Start a scan</h2>
    <form on:submit|preventDefault={start}>
      <label for="roots">Folders <span>(one path per line)</span></label>
      <textarea id="roots" bind:value={roots} placeholder="Leave blank to use your configured or default folders" disabled={busy}></textarea>
      <button type="submit" disabled={busy || !token}>{busy ? 'Scanning…' : 'Start scan'}</button>
    </form>
    {#if progress}<p class="progress" role="status">{progress.status === 'running' ? 'Scanning' : progress.status}: {progress.path || 'Starting…'}</p>{/if}
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  </section>
  {#if progress && progress.status === 'complete'}
    <section class="results" aria-labelledby="results-title">
      <div class="result-heading"><h2 id="results-title">Scan results</h2><span>{results.length} items</span></div>
      {#if results.length === 0}<p>No removable items found.</p>{/if}
      {#each results as item}
        <article class="result">
          <div><strong>{item.category}</strong><p class="path">{item.path}</p><p>{item.reason}</p></div>
          <div class="meta"><strong>{size(item.size)}</strong><span>{item.safety}</span></div>
        </article>
      {/each}
    </section>
  {/if}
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
  .progress, .path { overflow-wrap: anywhere; }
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
