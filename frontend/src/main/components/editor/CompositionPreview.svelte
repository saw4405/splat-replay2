<script lang="ts">
  import { onDestroy } from 'svelte';
  import type { Asset, Timeline } from '../../api/editingProjects';
  import { formatTime, trackEnd } from '../../editor/timeline';
  import PreviewLayer from './PreviewLayer.svelte';
  interface Props {
    timeline: Timeline;
    assets: Asset[];
    frame?: number;
    soloTrackId?: string;
  }
  let { timeline, assets, frame = $bindable(0), soloTrackId = '' }: Props = $props();
  let playing = $state(false);
  let lastTime = 0;
  let animation = 0;
  let duration = $derived(
    Math.max(
      0,
      ...timeline.tracks.map(trackEnd),
      ...timeline.markers.map((marker) => marker.frame),
      ...timeline.captions.map((caption) => caption.end_frame)
    )
  );
  function tick(time: number): void {
    if (!playing) return;
    if (lastTime) frame = Math.min(duration, frame + ((time - lastTime) * timeline.fps) / 1000);
    lastTime = time;
    if (frame >= duration) {
      playing = false;
      return;
    }
    animation = requestAnimationFrame(tick);
  }
  function toggle(): void {
    playing = !playing;
    if (playing) {
      if (frame >= duration) frame = 0;
      lastTime = 0;
      animation = requestAnimationFrame(tick);
    } else cancelAnimationFrame(animation);
  }
  onDestroy(() => cancelAnimationFrame(animation));
</script>

<div class="monitor-heading">
  <h3>プレビュー</h3>
</div>
<div class="preview-stage" style:--ratio={timeline.width / timeline.height}>
  <div class="canvas">
    {#each timeline.tracks as track (track.id)}
      {@const clips = [...track.clips].sort((left, right) => left.start_frame - right.start_frame)}
      {#each clips as clip, index (clip.id)}
        {#if frame >= clip.start_frame && frame < clip.start_frame + clip.duration_frames}
          <PreviewLayer
            {clip}
            {track}
            nextClip={clips[index + 1]}
            soloMuted={soloTrackId ? track.id !== soloTrackId : track.muted}
            asset={assets.find((asset) => asset.id === clip.asset_id)}
            {frame}
            fps={timeline.fps}
            height={timeline.height}
            {playing}
          />
        {/if}
      {/each}
    {/each}
    {#each timeline.captions as caption (caption.id)}
      {#if frame >= caption.start_frame && frame < caption.end_frame}<div class="caption">
          {caption.text}
        </div>{/if}
    {/each}
  </div>
</div>
<label class="preview-seek"
  ><span class="sr-only">再生位置</span><input
    type="range"
    min="0"
    max={duration}
    step="1"
    bind:value={frame}
  /></label
>
<div class="controls">
  <span class="time"
    ><b>{formatTime(Math.floor(frame), timeline.fps)}</b> / {formatTime(
      duration,
      timeline.fps
    )}</span
  >
  <button
    class="glass-icon-button"
    type="button"
    disabled={duration === 0}
    onclick={toggle}
    aria-label={playing ? '一時停止' : '再生'}>{playing ? 'Ⅱ' : '▶'}</button
  >
</div>
<p class="preview-note">
  簡易プレビュー：音量・色・切り抜きなどは書き出し結果と異なる場合があります。
</p>

<style>
  .monitor-heading {
    height: 32px;
    flex: none;
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 8px;
  }
  h3 {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    text-align: left;
  }
  .preview-stage {
    position: relative;
    flex: 1;
    min-height: 0;
    container-type: size;
    border: 1px solid rgba(var(--theme-rgb-white), 0.09);
    border-radius: 10px;
    background: rgba(var(--theme-rgb-black), 0.8);
    overflow: hidden;
  }
  .canvas {
    position: absolute;
    left: 50%;
    top: 50%;
    transform: translate(-50%, -50%);
    width: min(100cqw, calc(100cqh * var(--ratio)));
    height: min(100cqh, calc(100cqw / var(--ratio)));
    container-type: size;
    overflow: hidden;
    background: rgba(var(--theme-rgb-black), 0.8);
  }
  .caption {
    position: absolute;
    bottom: 5%;
    left: 5%;
    right: 5%;
    text-align: center;
    color: var(--theme-color-white);
    font-size: 4.5cqh;
    text-shadow: 1px 1px 3px var(--theme-color-black);
  }
  .controls {
    height: 48px;
    display: grid;
    grid-template-columns: 1fr auto 1fr;
    align-items: center;
    gap: 12px;
    flex: none;
  }
  .time {
    font-size: 12px;
    color: rgba(var(--theme-rgb-light-slate), 0.7);
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  .time b {
    color: var(--theme-color-white);
    font-weight: 600;
  }
  .controls button {
    border-radius: 50%;
    width: 36px;
    height: 36px;
    flex: none;
    padding: 0;
    display: grid;
    place-items: center;
    background: rgba(var(--theme-rgb-accent), 0.08);
    border: 1px solid rgba(var(--theme-rgb-accent), 0.3);
    color: var(--theme-accent-color);
    box-shadow: none;
    font-size: 13px;
    grid-column: 2;
  }
  .preview-seek {
    display: flex;
    flex: none;
    width: 100%;
    margin: 3px 0 0;
  }
  .preview-seek input {
    width: 100%;
    margin: 0;
    height: 14px;
    accent-color: var(--theme-accent-color);
    cursor: pointer;
  }
  .preview-note {
    margin: 0;
    font-size: 10px;
    line-height: 1.5;
    color: rgba(var(--theme-rgb-light-slate), 0.58);
    flex: none;
    text-align: left;
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
  }
  @media (max-width: 900px) {
    .monitor-heading {
      height: 24px;
    }
    .controls {
      height: 40px;
      gap: 8px;
    }
    .time {
      font-size: 10px;
    }
    .preview-note {
      font-size: 9px;
    }
  }
</style>
