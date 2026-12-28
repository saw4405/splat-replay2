<script lang="ts">
  /** 今の試合の描き終えた場面と、入れる演出の一覧。 */
  import { decorationFrameUrl, type DecorationStatus } from '../../../api/decoration';
  import { drawPercent, focusedMatch } from './decorationView';

  interface Props {
    status: DecorationStatus;
  }

  let { status }: Props = $props();

  const matchIndex = $derived(focusedMatch(status));
  const match = $derived(status.matches[matchIndex]);
  const readyFrames = $derived(
    new Set(match?.frames.filter((f) => f.ready).map((f) => f.number) ?? [])
  );

  function url(frame: number): string {
    return decorationFrameUrl(status.token, matchIndex, 'decorated', frame);
  }
</script>

{#if match}
  <div class="decoration-strip" aria-label="この試合の演出">
    <div class="strip-heading">
      <span>{matchIndex + 1}試合目の演出</span>
      <span class="strip-percent">{drawPercent(match)}%</span>
    </div>
    <div
      class="strip-bar"
      role="progressbar"
      aria-label="演出の描画"
      aria-valuemin="0"
      aria-valuemax="100"
      aria-valuenow={drawPercent(match)}
    >
      <span style={`width: ${drawPercent(match)}%;`}></span>
    </div>
    <div class="film" aria-hidden="true">
      {#each match.frames as frame (frame.number)}
        <div class="film-cell">
          {#if frame.ready}<img src={url(frame.number)} alt="" />{/if}
        </div>
      {/each}
    </div>
    <ul class="cards">
      {#each match.cards as card (`${card.kind}:${card.label}`)}
        <li class="card" class:ready={readyFrames.has(card.frame)}>
          <div class="card-picture">
            {#if readyFrames.has(card.frame)}
              <img src={url(card.frame)} alt={`${card.label}の場面`} />
            {/if}
          </div>
          <span class="card-label">
            {card.label}{#if card.count > 1}
              ×{card.count}{/if}
          </span>
        </li>
      {:else}
        <li class="card-waiting">録画を読み取ると、入れる演出がここに並びます</li>
      {/each}
    </ul>
  </div>
{/if}

<style>
  .decoration-strip {
    display: flex;
    flex-direction: column;
    gap: 0.4rem;
    min-width: 0;
  }

  .strip-heading {
    display: flex;
    justify-content: space-between;
    font-size: 0.85rem;
    font-weight: 700;
    color: rgba(var(--theme-rgb-white), 0.9);
  }

  .strip-percent {
    color: rgb(var(--theme-rgb-accent));
    font-variant-numeric: tabular-nums;
  }

  .strip-bar {
    height: 6px;
    border-radius: 999px;
    overflow: hidden;
    background: rgba(var(--theme-rgb-white), 0.1);
  }

  .strip-bar span {
    display: block;
    height: 100%;
    background: rgb(var(--theme-rgb-accent));
    transition: width 0.6s ease;
  }

  .film {
    display: flex;
    gap: 2px;
  }

  .film-cell {
    flex: 1 1 0;
    min-width: 0;
    aspect-ratio: 16 / 9;
    background: rgba(var(--theme-rgb-white), 0.07);
  }

  .film-cell img,
  .card-picture img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
    animation: appear 0.6s ease;
  }

  .cards {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(4.6rem, 1fr));
    align-content: start;
    gap: 0.35rem 0.5rem;
    margin: 0;
    padding: 0;
    list-style: none;
    min-height: 5.6rem;
  }

  .card {
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
    opacity: 0.55;
  }

  .card.ready {
    opacity: 1;
  }

  .card-picture {
    aspect-ratio: 16 / 9;
    border-radius: 6px;
    overflow: hidden;
    background: rgba(var(--theme-rgb-white), 0.07);
    border: 1px solid rgba(var(--theme-rgb-white), 0.14);
  }

  .card.ready .card-picture {
    border-color: rgba(var(--theme-rgb-accent), 0.6);
  }

  .card-label {
    font-size: 0.68rem;
    font-weight: 700;
    text-align: center;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: rgb(var(--theme-rgb-white));
  }

  .card-waiting {
    grid-column: 1 / -1;
    align-self: center;
    font-size: 0.8rem;
    color: rgba(var(--theme-rgb-white), 0.45);
  }

  @keyframes appear {
    from {
      opacity: 0;
      transform: scale(1.25);
    }
  }
</style>
