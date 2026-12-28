<script lang="ts">
  import type { Asset, Clip, Track } from '../../api/editingProjects';
  interface Props {
    clip: Clip;
    track: Track;
    nextClip?: Clip;
    asset?: Asset;
    frame: number;
    fps: number;
    playing: boolean;
    height: number;
    soloMuted: boolean;
  }
  let { clip, track, nextClip, asset, frame, fps, playing, height, soloMuted }: Props = $props();
  let media = $state<HTMLMediaElement>();
  let localFrame = $derived(frame - clip.start_frame);
  function sourceAt(position: number): { frame: number; speed: number } {
    let source = clip.source_frame;
    let remaining = position;
    const segments = clip.speed_segments.length
      ? clip.speed_segments
      : [{ duration_frames: clip.duration_frames, speed: clip.speed }];
    for (const segment of segments) {
      const length = Math.min(remaining, segment.duration_frames);
      source += length * segment.speed;
      remaining -= length;
      if (remaining <= 0) return { frame: source, speed: segment.speed };
    }
    return { frame: source, speed: segments[segments.length - 1].speed };
  }
  function valueAt(property: Clip['keyframes'][number]['property'], fallback: number): number {
    const keys = clip.keyframes
      .filter((key) => key.property === property)
      .sort((a, b) => a.frame - b.frame);
    if (!keys.length) return fallback;
    if (keys[0].frame > 0) keys.unshift({ frame: 0, property, value: fallback });
    for (let index = 1; index < keys.length; index++) {
      if (localFrame < keys[index].frame) {
        const a = keys[index - 1];
        const b = keys[index];
        return a.value + ((b.value - a.value) * (localFrame - a.frame)) / (b.frame - a.frame);
      }
    }
    return keys[keys.length - 1].value;
  }
  let source = $derived(sourceAt(localFrame));
  let seconds = $derived(Math.max(0, source.frame / fps));
  let fade = $derived(
    Math.min(
      1,
      clip.fade_in_frames ? localFrame / clip.fade_in_frames : 1,
      clip.fade_out_frames ? (clip.duration_frames - localFrame) / clip.fade_out_frames : 1
    )
  );
  let incoming = $derived(
    clip.transition ? Math.min(1, localFrame / clip.transition.duration_frames) : 1
  );
  let outgoing = $derived(
    nextClip?.transition
      ? Math.max(
          0,
          Math.min(1, (frame - nextClip.start_frame) / nextClip.transition.duration_frames)
        )
      : 0
  );
  let visualOpacity = $derived(
    valueAt('opacity', clip.transform.opacity) *
      (clip.transition?.kind === 'fade'
        ? Math.max(0, 2 * incoming - 1)
        : clip.transition?.kind === 'dissolve'
          ? incoming
          : 1) *
      (nextClip?.transition?.kind === 'fade' ? Math.max(0, 1 - 2 * outgoing) : 1)
  );
  let cropRight = $derived(
    Math.max(clip.transform.crop_right, clip.transition?.kind === 'wipe_right' ? 1 - incoming : 0)
  );
  let cropLeft = $derived(
    Math.max(clip.transform.crop_left, clip.transition?.kind === 'wipe_left' ? 1 - incoming : 0)
  );
  $effect(() => {
    if (!media) return;
    const element = media;
    const sync = (): void => {
      const canPlay = playing && source.speed >= 0.0625 && source.speed <= 16;
      if (
        Number.isFinite(element.duration) &&
        Math.abs(element.currentTime - seconds) > (canPlay ? 0.15 : 0.5 / fps)
      )
        element.currentTime = Math.min(seconds, element.duration);
      element.muted = soloMuted || clip.muted || !canPlay;
      element.volume = Math.min(
        1,
        Math.max(0, valueAt('volume', clip.volume) * fade * incoming * (1 - outgoing))
      );
      if (source.speed >= 0.0625 && source.speed <= 16) element.playbackRate = source.speed;
      if (canPlay) void element.play().catch(() => {});
      else element.pause();
    };
    sync();
    element.addEventListener('loadedmetadata', sync);
    return () => element.removeEventListener('loadedmetadata', sync);
  });
  let visualStyle = $derived(
    `transform: translate(${valueAt('x', clip.transform.x) * 100}cqw, ${valueAt('y', clip.transform.y) * 100}cqh) scale(${valueAt('scale', clip.transform.scale)}) rotate(${clip.transform.rotation}deg); opacity: ${visualOpacity}; filter: brightness(${1 + clip.transform.brightness}) saturate(${clip.transform.saturation}) contrast(${clip.transform.contrast}) blur(${clip.transform.blur}px); clip-path: inset(${clip.transform.crop_top * 100}% ${cropRight * 100}% ${clip.transform.crop_bottom * 100}% ${cropLeft * 100}%);`
  );
</script>

{#if clip.kind === 'audio' && asset}
  <audio bind:this={media} src={asset.url} preload="auto"></audio>
{:else if clip.kind === 'video' && asset}
  <!-- svelte-ignore a11y_media_has_caption -->
  <video
    bind:this={media}
    src={asset.url}
    preload="auto"
    style={visualStyle}
    class:hidden={track.hidden}
    class:fit={clip.transform.fit_canvas}
  ></video>
{:else if clip.kind === 'image' && asset && !track.hidden}
  <img src={asset.url} alt="" style={visualStyle} class:fit={clip.transform.fit_canvas} />
{:else if clip.kind === 'text' && !track.hidden}
  <div
    class="text"
    style={`${visualStyle}; font-size: ${(clip.style.font_size / height) * 100}cqh; color: ${clip.style.color}; -webkit-text-stroke: ${(clip.style.outline_width / height) * 100}cqh ${clip.style.outline_color}; font-family: ${clip.style.font_family}; background: ${clip.style.background_color};`}
  >
    {clip.text}
  </div>
{/if}

<style>
  video,
  img,
  .text {
    position: absolute;
    left: 50%;
    top: 50%;
    translate: -50% -50%;
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
  .text {
    white-space: pre-wrap;
    text-align: center;
    paint-order: stroke fill;
  }
  .hidden {
    visibility: hidden;
  }
  .fit {
    width: 100%;
    height: 100%;
  }
  audio {
    display: none;
  }
</style>
