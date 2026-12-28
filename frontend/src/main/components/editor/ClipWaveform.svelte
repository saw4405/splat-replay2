<script module lang="ts">
  const cache = new Map<string, Promise<number[]>>();

  function loadPeaks(projectId: string, assetId: string): Promise<number[]> {
    const url = `/api/edit-projects/${encodeURIComponent(projectId)}/waveform/${encodeURIComponent(assetId)}`;
    const cached = cache.get(url);
    if (cached) return cached;
    const pending = fetch(url).then(async (response) => {
      if (!response.ok) throw new Error('波形を取得できませんでした');
      const payload: { peaks: number[] } = await response.json();
      return payload.peaks;
    });
    cache.set(url, pending);
    if (cache.size > 120) {
      const oldest = cache.keys().next().value;
      if (oldest) cache.delete(oldest);
    }
    void pending.catch(() => cache.delete(url));
    return pending;
  }
</script>

<script lang="ts">
  import type { Clip } from '../../api/editingProjects';

  let {
    projectId,
    clip,
    sourceDuration,
    fps,
  }: {
    projectId: string;
    clip: Clip;
    sourceDuration: number;
    fps: number;
  } = $props();
  let peaks = $state<number[]>([]);
  let canvas = $state<HTMLCanvasElement>();

  $effect(() => {
    const assetId = clip.asset_id;
    peaks = [];
    if (!assetId || sourceDuration <= 0) return;
    let current = true;
    void loadPeaks(projectId, assetId)
      .then((data) => {
        if (current) peaks = data;
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  });

  function sourceAt(frame: number): { frame: number; audible: boolean } {
    let source = clip.source_frame;
    let remaining = frame;
    for (const segment of clip.speed_segments) {
      if (remaining < segment.duration_frames) {
        return { frame: source + remaining * segment.speed, audible: segment.speed !== 0 };
      }
      source += segment.duration_frames * segment.speed;
      remaining -= segment.duration_frames;
    }
    return { frame: source + remaining * clip.speed, audible: clip.speed !== 0 };
  }

  $effect(() => {
    if (!canvas || !peaks.length) return;
    const context = canvas.getContext('2d');
    if (!context) return;
    const { width, height } = canvas;
    context.clearRect(0, 0, width, height);
    const textColor = getComputedStyle(canvas).color;
    context.fillStyle = textColor;
    for (let x = 0; x < width; x++) {
      const source = sourceAt((x / width) * clip.duration_frames);
      if (!source.audible || source.frame < 0) continue;
      const index = Math.floor((source.frame / (fps * sourceDuration)) * peaks.length);
      const magnitude = Math.max(0, Math.min(1, peaks[index] ?? 0));
      const length = magnitude * height;
      context.fillRect(x, (height - length) / 2, 1, length);
    }
  });
</script>

{#if peaks.length}
  <canvas bind:this={canvas} width="220" height="28" aria-hidden="true"></canvas>
{/if}

<style>
  canvas {
    position: absolute;
    inset: auto 0 0;
    width: 100%;
    height: 1rem;
    opacity: 0.45;
    color: rgba(var(--theme-rgb-success), 0.8);
    pointer-events: none;
  }
</style>
