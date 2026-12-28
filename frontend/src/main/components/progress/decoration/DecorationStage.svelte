<script lang="ts">
  /** 映像の枠に重ねて、演出が塗られていく様子とサムネイルの組み上がりを見せる。 */
  import { untrack } from 'svelte';
  import {
    decorationFrameUrl,
    thumbnailStepUrl,
    type DecorationStatus,
  } from '../../../api/decoration';
  import { focusedMatch, stageLabel } from './decorationView';
  import { inkReveal } from './inkReveal';

  interface Props {
    status: DecorationStatus;
    /** サムネイルを組み上げている間は true。終わるまで表示を切り替えない。 */
    onAssembling?: (assembling: boolean) => void;
  }

  let { status, onAssembling }: Props = $props();

  const FRAME_MS = 2400;
  const STEP_MS = 700;
  const HOLD_MS = 1600;

  // status はポーリングのたびに入れ替わるので、effect は値が変わったときだけ動く
  // ように、必要な値を1つずつ取り出して依存する
  const token = $derived(status.token);
  const paused = $derived(status.paused);
  const steps = $derived(status.thumbnail_steps);
  const matchIndex = $derived(focusedMatch(status));
  const match = $derived(status.matches[matchIndex]);
  const videoId = $derived(match?.video_id ?? '');
  const reading = $derived(match?.phase === 'reading');
  const readingSeconds = $derived(
    match && match.total > 0 ? Math.floor(30 + (match.done / match.total) * 240) : 30
  );
  const hasReady = $derived(match?.frames.some((frame) => frame.ready) ?? false);
  let shown = $state<{ key: string; raw: string; decorated: string } | null>(null);
  let rawPreview = $state('');
  let thumbnailStep = $state(-1);
  let tick = $state(0);
  const seen = new Set<string>();

  $effect(() => {
    const timer = setInterval(() => (tick += 1), FRAME_MS);
    return () => clearInterval(timer);
  });

  // 出来たコマを、時間順に1枚ずつ見せる
  $effect(() => {
    void tick;
    const index = matchIndex;
    if (!hasReady || paused) return;
    untrack(() => {
      const next = match?.frames.find((f) => f.ready && !seen.has(`${index}:${f.number}`));
      if (!next) return;
      seen.add(`${index}:${next.number}`);
      shown = {
        key: `${token}:${index}:${next.number}`,
        raw: decorationFrameUrl(token, index, 'raw', next.number),
        decorated: decorationFrameUrl(token, index, 'decorated', next.number),
      };
    });
  });

  // 読み取り中は、まだ描いたコマが無いので、元の録画を順に見せる
  $effect(() => {
    if (!reading || paused || !videoId) return;
    rawPreview = `/api/assets/recorded/${encodeURIComponent(videoId)}/frame?t=${readingSeconds}&w=960`;
    shown = null;
  });

  $effect(() => {
    const count = steps;
    const owner = token;
    if (count <= 0) return;
    untrack(() => onAssembling?.(true));
    thumbnailStep = 0;
    let done: ReturnType<typeof setTimeout> | null = null;
    const timer = setInterval(() => {
      if (thumbnailStep < count - 1) {
        thumbnailStep += 1;
        return;
      }
      clearInterval(timer);
      done = setTimeout(() => untrack(() => onAssembling?.(false)), HOLD_MS);
    }, STEP_MS);
    // 消える前に絵を読み込んでおく
    for (let step = 0; step < count; step += 1) new Image().src = thumbnailStepUrl(owner, step);
    return () => {
      clearInterval(timer);
      if (done) clearTimeout(done);
    };
  });
</script>

<div class="decoration-stage" data-testid="decoration-stage">
  {#if thumbnailStep >= 0}
    {#if thumbnailStep === 0 && shown}
      <img class="stage-picture backdrop" src={shown.decorated} alt="" />
    {/if}
    <img
      class="stage-picture"
      class:first-step={thumbnailStep === 0}
      src={thumbnailStepUrl(token, thumbnailStep)}
      alt="組み立て中のサムネイル"
    />
  {:else if shown}
    {#key shown.key}
      <img class="stage-picture" src={shown.decorated} alt="演出を付けた場面" />
      <canvas
        class="stage-picture raw-layer"
        width="960"
        height="540"
        aria-hidden="true"
        use:inkReveal={shown.raw}
      ></canvas>
    {/key}
  {:else if rawPreview}
    <img class="stage-picture raw-layer" src={rawPreview} alt="読み取り中の録画" />
  {/if}
  <p class="stage-label" class:paused={status.paused} role="status">{stageLabel(status)}</p>
</div>

<style>
  .decoration-stage {
    position: absolute;
    inset: 0;
    z-index: 5;
    background: rgb(var(--theme-rgb-black));
  }

  .stage-picture {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }

  /* 最初の1枚は地が黒いので、直前の場面を暗くして敷く */
  .backdrop {
    filter: brightness(0.3);
  }

  .first-step {
    mix-blend-mode: lighten;
  }

  .raw-layer {
    filter: grayscale(1) brightness(0.55);
  }

  .stage-label {
    position: absolute;
    left: 50%;
    bottom: 0.6rem;
    transform: translateX(-50%);
    margin: 0;
    padding: 0.3rem 0.9rem;
    border-radius: 999px;
    white-space: nowrap;
    font-size: 0.85rem;
    font-weight: 700;
    color: rgb(var(--theme-rgb-white));
    background: rgba(var(--theme-rgb-black), 0.72);
    border: 1px solid rgba(var(--theme-rgb-accent), 0.45);
  }

  .stage-label.paused {
    border-color: rgb(var(--theme-rgb-warning));
    color: rgb(var(--theme-rgb-warning));
  }
</style>
