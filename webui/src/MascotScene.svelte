<script lang="ts">
  export let mode: 'scan' | 'doors';
</script>

<div class="scene" class:corridor={mode === 'doors'} aria-hidden="true">
  {#if mode === 'scan'}
    <svg viewBox="0 0 230 122" class="search-scene">
      <ellipse class="search-glow" cx="156" cy="88" rx="39" ry="13" fill="#a5dbc6" opacity=".3"/>
      <path d="M157 61h27l6 6v29h-33z" fill="#e0eee4" opacity=".8"/><path d="M184 61v7h6m-27 6h20m-20 6h16" fill="none" stroke="#72a493" stroke-width="2"/>
      <path d="M61 101l3-25q2-9 12-11h15q10 2 12 11l4 25z" fill="#182229" stroke="#d2e6df" stroke-width="1"/>
      <path d="M76 67l7 17 7-17-7 3z" fill="#f4f3e8"/><path d="M83 70l3 3-2 4 3 12-4 4-4-4 3-12-2-4z" fill="#326b5e"/>
      <path d="M60 43l-4-18q8-5 17 5m31 13 3-18q-8-5-17 5" fill="#8f9b94" stroke="#263b37" stroke-width="3"/><path d="M62 31l2 9 6-7m30-2-2 9-6-7" fill="#d0b1a1"/>
      <ellipse cx="83" cy="48" rx="25" ry="22" fill="#aebbb0" stroke="#263b37" stroke-width="3"/>
      <path d="M62 43q10-11 20-2l1 11q-10 10-19 1zm42 0q-10-11-20-2l-1 11q10 10 19 1z" fill="#495951"/>
      <rect x="61" y="41" width="20" height="10" rx="4" fill="#172427"/><rect x="85" y="41" width="20" height="10" rx="4" fill="#172427"/><path d="M81 44h4" stroke="#172427" stroke-width="3"/>
      <ellipse cx="83" cy="57" rx="12" ry="8" fill="#e1dfce"/><path d="M79 54q4-3 8 0l-4 4z" fill="#263531"/><path d="M80 61q3 2 6 0" fill="none" stroke="#65786c" stroke-width="1.4"/>
      <path d="M66 74l-10 16 6 4 14-13" fill="#253138" stroke="#c8dcd4" stroke-width="1"/><circle cx="57" cy="91" r="4" fill="#adb9ac"/>
      <path d="M97 73l11 9 11-2 2 6-15 4-14-9" fill="#253138" stroke="#c8dcd4" stroke-width="1"/><circle cx="119" cy="82" r="4" fill="#adb9ac"/>
      <g class="lens"><circle cx="125" cy="72" r="11" fill="#c7eee4" fill-opacity=".4" stroke="#e0f6ea" stroke-width="3"/><path d="M117 80l-8 9" stroke="#e0f6ea" stroke-width="4" stroke-linecap="round"/><path d="M121 67q3-3 7-2" fill="none" stroke="#fff" stroke-width="1.5" opacity=".8"/></g>
    </svg>
  {:else}
    <svg viewBox="240 0 320 180" preserveAspectRatio="xMidYMid meet" class="corridor-scene">
      <defs>
        <linearGradient id="mascot-wall" x1="0" x2="1" y1="0" y2="0"><stop stop-color="#b6cdc2"/><stop offset="1" stop-color="#e4ede3"/></linearGradient>
        <linearGradient id="mascot-floor" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#a7bba9"/><stop offset="1" stop-color="#d5ddc8"/></linearGradient>
      </defs>
      <path d="M0 35L600 0v148L0 92z" fill="url(#mascot-wall)"/><path d="M0 92l600 56v32H0z" fill="url(#mascot-floor)"/><path d="M0 92l600 56" stroke="#557469" stroke-width="2"/><path class="corridor-lines" d="M0 108l600 56M0 121l600 56" stroke="#a1b5a5" stroke-width="1" opacity=".55"/>
      {#each ['a', 'b'] as door}
        <g class="conveyor-door" class:conveyor-b={door === 'b'} class:conveyor-a={door === 'a'}>
          <path d="M-38-132l76-5V0l-76-7z" fill="#304e45" stroke="#edf4e9" stroke-width="5"/><path d="M-32-126l64-4V-7l-64-6z" fill="#1e3c36"/>
          <g class="door-file"><rect x="-12" y="-86" width="24" height="31" rx="2" fill="#bde3cd"/><path d="M-7-77H7m-14 6H7m-14 6H4" stroke="#598c77" stroke-width="1.5"/></g>
          <g class="door-leaf"><path d="M-32-126l64-4V-7l-64-6z" fill="#dfba82" stroke="#9e7d50" stroke-width="3"/><path d="M-24-117l47-3v95l-47-5z" fill="none" stroke="#b48b5c" stroke-width="2"/><circle cx="18" cy="-61" r="3" fill="#7a603e"/></g>
        </g>
      {/each}
      <path class="corridor-shot" d="M438 126l-13-61 7 11 2-5 7 53z" fill="#fbe27a" stroke="#fff4b1" stroke-width="1.2"/>
      <g transform="translate(480 151) scale(.9)"><g class="hero-bob">
        <ellipse cx="0" cy="1" rx="26" ry="4" fill="#526f61" opacity=".22"/>
        <path d="M-15-2l-4-26q0-12 11-15H8q11 3 11 15l-4 26z" fill="#1b292c" stroke="#d6e5d9" stroke-width="1"/>
        <path d="M-8-42 0-22l8-20-8 3z" fill="#f1f2e7"/><path d="m0-39 3 3-2 4 3 10-4 4-4-4 3-10-2-4z" fill="#448c74"/>
        <path d="M-23-64l-4-16q9-4 16 4m34 12 4-16q-9-4-16 4" fill="#a5b5a9" stroke="#38534a" stroke-width="3"/>
        <ellipse cx="0" cy="-61" rx="25" ry="21" fill="#b6c6b8" stroke="#38534a" stroke-width="3"/>
        <path d="M-20-66q10-8 19-1v12q-10 8-19 0zm40 0q-10-8-19-1v12q10 8 19 0z" fill="#65776d"/>
        <rect x="-21" y="-68" width="19" height="9" rx="4" fill="#142423"/><rect x="2" y="-68" width="19" height="9" rx="4" fill="#142423"/><path d="M-2-65h4" stroke="#142423" stroke-width="3"/>
        <ellipse cx="0" cy="-52" rx="11" ry="7" fill="#f0ecdd"/><path d="M-4-54q4-3 8 0l-4 4z" fill="#263531"/>
        <path d="M-12-34l-13 9-7-2-2 6 11 3 15-8" fill="#263538" stroke="#d0dfd6"/><circle cx="-33" cy="-24" r="3.5" fill="#b5c7b9"/>
        <path d="M-48-28h14v6h-5l-2 5h-4l1-5h-4z" fill="#9dbfb0" stroke="#203b33"/>
        <path class="hero-kick" d="M-7-12l-5 9-7 3" fill="none" stroke="#172427" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/><path class="hero-leg-back" d="M8-12l4 9 6 3" fill="none" stroke="#172427" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>
      </g></g>
      <path class="corridor-shot" fill="#fff1a7" d="M425 60l3 5 6-1-3 5 3 5-6-2-3 5-2-6-6-1 5-3-1-5z"/>
    </svg>
  {/if}
</div>

<style>
  .scene { width: 100%; height: 100%; overflow: hidden; background: radial-gradient(ellipse at 42% 100%, #3b7868 0%, #224a42 42%, #183833 75%); }
  .scene.corridor { background: #dce7df; }
  svg { display: block; width: 100%; height: 100%; }
  .search-scene { min-width: 180px; }
  .corridor-scene { background: #c9d9cf; transform: scaleX(-1); }
  .lens { transform-origin: 105px 69px; animation: search 2.8s ease-in-out infinite; }
  .search-glow { transform-origin: 148px 78px; animation: pulse 2.8s ease-in-out infinite; }
  .conveyor-door { animation: approach 4.8s linear infinite; }
  .conveyor-b, .conveyor-b .door-leaf, .conveyor-b .door-file { animation-delay: -2.4s; }
  .door-leaf { transform-box: fill-box; transform-origin: left center; animation: open-door 4.8s linear infinite; }
  .door-file { animation: hit-file 4.8s linear infinite; }
  .hero-bob { animation: jog .35s ease-in-out infinite alternate; }
  .hero-leg-back { transform-origin: 8px -12px; animation: stride .35s ease-in-out infinite alternate; }
  .hero-kick { transform-origin: -7px -12px; animation: kick 4.8s linear infinite; }
  .corridor-shot { animation: fire 4.8s linear infinite; }
  .corridor-lines { stroke-dasharray: 12 8; animation: floor-move .7s linear infinite; }
  @keyframes search { 0%,100% { transform: rotate(-13deg) translateX(-3px); } 50% { transform: rotate(12deg) translateX(8px); } }
  @keyframes pulse { 0%,100% { opacity: .35; } 50% { opacity: .8; } }
  @keyframes approach { 0% { transform: translate(290px,119px) scale(.60); opacity: 0; } 4% { opacity: 1; } 33%,50% { transform: translate(425px,131px) scale(1); opacity: 1; } 88%,100% { transform: translate(625px,150px) scale(1.22); opacity: 0; } }
  @keyframes open-door { 0%,33% { transform: scaleX(1); } 36%,88% { transform: scaleX(.22) skewY(-5deg); } 100% { transform: scaleX(1); } }
  @keyframes hit-file { 0%,38% { opacity: 1; } 42%,88% { opacity: .12; } 100% { opacity: 1; } }
  @keyframes jog { from { transform: translateY(0); } to { transform: translateY(-2px); } }
  @keyframes stride { from { transform: rotate(-25deg); } to { transform: rotate(25deg); } }
  @keyframes floor-move { to { stroke-dashoffset: -20; } }
  @keyframes kick { 0%,31%,37%,81%,87%,100% { transform: rotate(0); } 34%,84% { transform: rotate(55deg); } }
  @keyframes fire { 0%,36%,43%,86%,93%,100% { opacity: 0; } 38%,41%,88%,91% { opacity: 1; } }
  @media (prefers-reduced-motion: reduce) {
    .lens, .search-glow, .conveyor-door, .door-leaf, .door-file, .hero-bob, .hero-kick, .hero-leg-back, .corridor-shot, .corridor-lines { animation: none !important; }
    .conveyor-a { transform: translate(425px,131px) scale(1); }
    .conveyor-b { transform: translate(300px,120px) scale(.65); }
    .corridor-shot { opacity: 0; }
  }
</style>
