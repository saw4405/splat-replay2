<script lang="ts">
  /** 映像の左に置く、マッチ・ルール・工程・試合ごとの成績。 */
  import type { DecorationStatus } from '../../api/decoration';
  import type { VideoAssetPayload } from '../../api/types';
  import { drawPercent, focusedMatch, windowStart } from './decoration/decorationView';

  interface Step {
    label: string;
    state: 'done' | 'active' | 'pending';
    detail: string;
  }

  interface Props {
    matchName: string;
    ruleName: string;
    dateLabel: string;
    clips: VideoAssetPayload[];
    /** SSE の今の工程 */
    stepKey: string | null;
    /** 演出の工程に添える「n / N試合」 */
    decorateMessage: string | null;
    stepPercent: number | null;
    decoration: DecorationStatus | null;
    /** 結合中の試合の位置 */
    mergingIndex: number;
    stageName: (name: string | undefined) => string;
  }

  let {
    matchName,
    ruleName,
    dateLabel,
    clips,
    stepKey,
    decorateMessage,
    stepPercent,
    decoration,
    mergingIndex,
    stageName,
  }: Props = $props();

  const VISIBLE = 4;
  const FINISHING = ['subtitle', 'metadata', 'thumbnail', 'volume', 'save'];

  const steps = $derived.by<Step[]>(() => {
    const finishing = stepKey !== null && FINISHING.includes(stepKey);
    const joining = stepKey === 'concat';
    const drawingThumbnail = stepKey === 'decorate' && decoration?.stage === 'thumbnail';
    const decorating = stepKey === 'decorate' && !drawingThumbnail;
    const current = decoration ? decoration.matches[focusedMatch(decoration)] : null;
    const percent = stepPercent === null ? '' : `${Math.round(stepPercent)}%`;
    const rows: Step[] = [];
    if (decoration || decorateMessage) {
      rows.push(
        {
          label: '演出',
          state: decorating
            ? 'active'
            : joining || finishing || drawingThumbnail
              ? 'done'
              : 'pending',
          detail: decorating && current ? `${drawPercent(current)}%` : '',
        },
        {
          label: 'サムネイル',
          state: drawingThumbnail ? 'active' : joining || finishing ? 'done' : 'pending',
          detail: '',
        }
      );
    }
    rows.push(
      {
        label: '結合',
        state: joining ? 'active' : finishing ? 'done' : 'pending',
        detail: joining ? percent : '',
      },
      {
        label: '仕上げ',
        state: finishing ? 'active' : 'pending',
        detail: stepKey === 'thumbnail' ? percent : '',
      }
    );
    return rows;
  });

  const current = $derived(
    stepKey === 'decorate' && decoration ? focusedMatch(decoration) : mergingIndex
  );
  const start = $derived(windowStart(current, clips.length, VISIBLE));

  function matchState(index: number): string {
    const entry = decoration?.matches.find((m) => m.video_id === clips[index]?.video_id);
    if (stepKey === 'decorate' && entry) {
      if (entry.status === 'active') return '演出中';
      if (entry.status === 'done') return '演出済み';
      if (entry.status === 'failed') return '演出なし';
    }
    return '';
  }
</script>

<aside class="edit-sidebar" aria-label="この動画の内容">
  <dl class="conditions">
    <div>
      <dt>MATCH</dt>
      <dd>{matchName}</dd>
    </div>
    <div>
      <dt>RULE</dt>
      <dd>{ruleName}</dd>
    </div>
  </dl>
  {#if dateLabel}<p class="date paintball-font">{dateLabel}</p>{/if}

  <ol class="steps" aria-label="編集の工程">
    {#each steps as step (step.label)}
      <li class={step.state} aria-current={step.state === 'active' ? 'step' : undefined}>
        <span class="mark"
          >{step.state === 'done' ? '✓' : step.state === 'active' ? '▶' : '・'}</span
        >
        <span>{step.label}</span>
        <span class="detail">{step.detail}</span>
      </li>
    {/each}
  </ol>
  {#if decorateMessage}
    <p class="decorate-status" role="status">演出 {decorateMessage}</p>
  {/if}

  <ul class="matches" aria-label="試合の成績">
    {#each clips.slice(start, start + VISIBLE) as clip, offset (clip.video_id)}
      {@const index = start + offset}
      <li
        class:current={index === current}
        class:win={clip.judgement === 'WIN'}
        class:lose={clip.judgement === 'LOSE'}
      >
        <div class="match-head">
          <span class="judgement paintball-font">{clip.judgement}</span>
          <span class="state">{matchState(index)}</span>
        </div>
        <div class="stage">{stageName(clip.stage_name)}</div>
        <div class="stats">
          {clip.kill}K / {clip.death}D / {clip.special}S
          {#if clip.gold_medals > 0}<span>🥇×{clip.gold_medals}</span>{/if}
          {#if clip.silver_medals > 0}<span>🥈×{clip.silver_medals}</span>{/if}
        </div>
      </li>
    {/each}
  </ul>
  {#if clips.length > VISIBLE}
    <p class="range">{start + 1}–{start + VISIBLE} / {clips.length}試合</p>
  {/if}
</aside>

<style>
  .edit-sidebar {
    display: flex;
    flex-direction: column;
    gap: 0.6rem;
    width: 12.5rem;
    flex-shrink: 0;
    min-height: 0;
    overflow-y: auto;
  }

  .conditions {
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
    margin: 0;
  }

  dt {
    font-size: 0.68rem;
    color: rgba(var(--theme-rgb-white), 0.45);
  }

  dd {
    margin: 0;
    font-size: 0.95rem;
    font-weight: 700;
    color: rgb(var(--theme-rgb-accent));
  }

  .date,
  .range,
  .decorate-status {
    margin: 0;
    font-size: 0.78rem;
    color: rgba(var(--theme-rgb-white), 0.6);
  }

  .decorate-status {
    color: rgb(var(--theme-rgb-accent));
    font-weight: 700;
  }

  .steps,
  .matches {
    display: flex;
    flex-direction: column;
    gap: 0.3rem;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .steps li {
    display: flex;
    gap: 0.4rem;
    font-size: 0.82rem;
    color: rgba(var(--theme-rgb-white), 0.4);
  }

  .steps li.done {
    color: rgba(var(--theme-rgb-white), 0.75);
  }

  .steps li.active {
    color: rgb(var(--theme-rgb-white));
    font-weight: 700;
  }

  .mark {
    width: 1rem;
    color: rgb(var(--theme-rgb-accent));
  }

  .detail {
    margin-left: auto;
    font-variant-numeric: tabular-nums;
  }

  .matches li {
    padding: 0.35rem 0.5rem;
    border-radius: 6px;
    border-left: 3px solid rgba(var(--theme-rgb-white), 0.2);
    background: rgba(var(--theme-rgb-white), 0.05);
    font-size: 0.75rem;
    color: rgba(var(--theme-rgb-white), 0.75);
  }

  .matches li.win {
    border-left-color: rgb(var(--theme-rgb-gold));
  }

  .matches li.lose {
    border-left-color: rgb(var(--theme-rgb-info-strong));
  }

  .matches li.current {
    background: rgba(var(--theme-rgb-accent), 0.14);
    color: rgb(var(--theme-rgb-white));
  }

  .match-head {
    display: flex;
    justify-content: space-between;
    font-weight: 700;
  }

  .state {
    font-size: 0.68rem;
    color: rgb(var(--theme-rgb-accent));
  }

  @media (max-width: 56.25rem) {
    .edit-sidebar {
      width: 100%;
      overflow: visible;
    }

    .conditions {
      flex-direction: row;
      gap: 1rem;
    }

    .matches,
    .range,
    .date,
    .decorate-status {
      display: none;
    }

    .edit-sidebar {
      gap: 0.3rem;
    }

    .conditions dt {
      display: none;
    }

    .steps {
      flex-direction: row;
      flex-wrap: wrap;
      gap: 0.6rem;
    }

    .detail {
      margin-left: 0;
    }
  }
</style>
