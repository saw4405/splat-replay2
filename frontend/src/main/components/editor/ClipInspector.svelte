<script lang="ts">
  import type { Clip } from '../../api/editingProjects';
  interface Props {
    clip: Clip;
    fps: number;
    onDelete: () => void;
  }
  let { clip, fps, onDelete }: Props = $props();
  const properties = ['x', 'y', 'scale', 'opacity', 'volume'] as const;
  function addKeyframe(): void {
    const property = properties.find(
      (value) => !clip.keyframes.some((key) => key.frame === 0 && key.property === value)
    );
    if (property)
      clip.keyframes.push({
        frame: 0,
        property,
        value: property === 'scale' || property === 'opacity' || property === 'volume' ? 1 : 0,
      });
  }
</script>

<div class="inspector">
  <h3>クリップの調整</h3>
  <label>名前<input bind:value={clip.name} /></label>
  <div class="pair">
    <label>開始フレーム<input type="number" min="0" step="1" bind:value={clip.start_frame} /></label
    ><label
      >長さ（フレーム）<input
        type="number"
        min="1"
        step="1"
        bind:value={clip.duration_frames}
      /></label
    >
  </div>
  <small>{fps} fps ／ 元映像の開始位置や長さはフレーム単位で指定します</small>
  {#if clip.kind !== 'text'}
    <div class="pair">
      <label
        >素材の開始フレーム<input
          type="number"
          min="0"
          step="1"
          bind:value={clip.source_frame}
        /></label
      ><label
        >再生速度<input
          type="number"
          min="-32"
          max="32"
          step="0.05"
          bind:value={clip.speed}
        /></label
      >
    </div>
    <p class="hint">速度 0 は静止、負の値は逆再生です。0.05 未満の値は指定できません。</p>
  {/if}
  {#if clip.kind !== 'text'}
    <details>
      <summary>速度区間</summary>
      <p class="hint">
        各区間の長さの合計をクリップの長さに合わせます。区間がある場合、上の再生速度より優先されます。
      </p>
      {#each clip.speed_segments as segment, index}
        <div class="pair">
          <label
            >区間 {index + 1} の長さ<input
              type="number"
              min="1"
              bind:value={segment.duration_frames}
            /></label
          >
          <label
            >速度<input
              type="number"
              min="-32"
              max="32"
              step="0.05"
              bind:value={segment.speed}
            /></label
          >
        </div>
      {/each}
      <div class="segment-actions">
        <button
          class="glass-pill"
          type="button"
          onclick={() => {
            if (!clip.speed_segments.length)
              clip.speed_segments = [{ duration_frames: clip.duration_frames, speed: clip.speed }];
            else {
              const last = clip.speed_segments[clip.speed_segments.length - 1];
              if (last.duration_frames > 1) {
                const length = Math.floor(last.duration_frames / 2);
                last.duration_frames -= length;
                clip.speed_segments.push({ duration_frames: length, speed: last.speed });
              }
            }
          }}>区間を追加</button
        >
        {#if clip.speed_segments.length}<button
            class="glass-pill"
            type="button"
            onclick={() => (clip.speed_segments = [])}>区間を解除</button
          >{/if}
      </div>
    </details>
  {/if}
  {#if clip.kind === 'text'}
    <label>テキスト<textarea rows="3" bind:value={clip.text}></textarea></label>
    <div class="pair">
      <label
        >文字サイズ<input
          type="number"
          min="1"
          max="1000"
          bind:value={clip.style.font_size}
        /></label
      ><label>文字色<input type="color" bind:value={clip.style.color} /></label>
    </div>
    <div class="pair">
      <label>縁取り色<input type="color" bind:value={clip.style.outline_color} /></label><label
        >縁の太さ<input
          type="number"
          min="0"
          max="100"
          bind:value={clip.style.outline_width}
        /></label
      >
    </div>
    <label>フォント（標準は sans-serif）<input bind:value={clip.style.font_family} /></label>
    <label class="check"
      ><input
        type="checkbox"
        checked={clip.style.background_color !== 'transparent'}
        onchange={(event) =>
          (clip.style.background_color = event.currentTarget.checked ? '#000000' : 'transparent')}
      /> 背景色を付ける</label
    >
    {#if clip.style.background_color !== 'transparent'}<label
        >背景色<input type="color" bind:value={clip.style.background_color} /></label
      >{/if}
  {/if}
  {#if clip.kind !== 'audio'}
    <details open>
      <summary>映像</summary>
      {#if clip.kind === 'video' || clip.kind === 'image'}
        <label class="check"
          ><input type="checkbox" bind:checked={clip.transform.fit_canvas} /> 縦横比を保って画面に合わせる</label
        >
      {/if}
      <div class="pair">
        <label
          >位置 X<input
            type="number"
            min="-4"
            max="4"
            step="0.01"
            bind:value={clip.transform.x}
          /></label
        ><label
          >位置 Y<input
            type="number"
            min="-4"
            max="4"
            step="0.01"
            bind:value={clip.transform.y}
          /></label
        >
      </div>
      <div class="pair">
        <label
          >拡大率<input
            type="number"
            min="0.01"
            max="8"
            step="0.01"
            bind:value={clip.transform.scale}
          /></label
        ><label
          >回転（度）<input
            type="number"
            min="-360"
            max="360"
            step="1"
            bind:value={clip.transform.rotation}
          /></label
        >
      </div>
      <div class="pair">
        <label
          >不透明度<input
            type="number"
            min="0"
            max="1"
            step="0.01"
            bind:value={clip.transform.opacity}
          /></label
        ><label
          >ぼかし<input
            type="number"
            min="0"
            max="100"
            step="1"
            bind:value={clip.transform.blur}
          /></label
        >
      </div>
      <div class="pair">
        <label
          >明るさ<input
            type="number"
            min="-1"
            max="1"
            step="0.01"
            bind:value={clip.transform.brightness}
          /></label
        ><label
          >彩度<input
            type="number"
            min="0"
            max="3"
            step="0.01"
            bind:value={clip.transform.saturation}
          /></label
        >
      </div>
      <div class="pair">
        <label
          >コントラスト<input
            type="number"
            min="0"
            max="3"
            step="0.01"
            bind:value={clip.transform.contrast}
          /></label
        >
      </div>
      <div class="pair">
        <label
          >切り抜き 左<input
            type="number"
            min="0"
            max="0.99"
            step="0.01"
            bind:value={clip.transform.crop_left}
          /></label
        ><label
          >右<input
            type="number"
            min="0"
            max="0.99"
            step="0.01"
            bind:value={clip.transform.crop_right}
          /></label
        >
      </div>
      <div class="pair">
        <label
          >切り抜き 上<input
            type="number"
            min="0"
            max="0.99"
            step="0.01"
            bind:value={clip.transform.crop_top}
          /></label
        ><label
          >下<input
            type="number"
            min="0"
            max="0.99"
            step="0.01"
            bind:value={clip.transform.crop_bottom}
          /></label
        >
      </div>
    </details>
  {/if}
  <details>
    <summary>音声とフェード</summary>
    <label>音量<input type="number" min="0" max="4" step="0.01" bind:value={clip.volume} /></label
    ><label class="check"><input type="checkbox" bind:checked={clip.muted} /> ミュート</label>
    <div class="pair">
      <label
        >フェードイン（フレーム）<input
          type="number"
          min="0"
          bind:value={clip.fade_in_frames}
        /></label
      ><label
        >フェードアウト（フレーム）<input
          type="number"
          min="0"
          bind:value={clip.fade_out_frames}
        /></label
      >
    </div>
  </details>
  <details>
    <summary>キーフレーム</summary>
    <p class="hint">位置はクリップ先頭からのフレーム数です。</p>
    {#each clip.keyframes as key, index}
      <div class="keyframe">
        <label
          >対象<select bind:value={key.property}
            >{#each properties as property}<option value={property}>{property}</option
              >{/each}</select
          ></label
        ><label
          >位置<input
            type="number"
            min="0"
            max={clip.duration_frames - 1}
            bind:value={key.frame}
          /></label
        ><label>値<input type="number" step="0.01" bind:value={key.value} /></label><button
          class="glass-icon-button"
          type="button"
          aria-label="キーフレームを削除"
          onclick={() => clip.keyframes.splice(index, 1)}>×</button
        >
      </div>
    {/each}<button class="glass-pill" type="button" onclick={addKeyframe}>キーフレームを追加</button
    >
  </details>
  <details>
    <summary>トランジション</summary>
    <p class="hint">前のクリップとの重なりと同じ長さを指定します。</p>
    <label
      >種類<select
        value={clip.transition?.kind ?? ''}
        onchange={(event) => {
          const kind = event.currentTarget.value as NonNullable<Clip['transition']>['kind'] | '';
          clip.transition = kind
            ? { kind, duration_frames: clip.transition?.duration_frames ?? 1 }
            : null;
        }}
        ><option value="">なし</option><option value="dissolve">ディゾルブ</option><option
          value="fade">フェード</option
        ><option value="wipe_left">左ワイプ</option><option value="wipe_right">右ワイプ</option
        ></select
      ></label
    >
    {#if clip.transition}<label
        >長さ（フレーム）<input
          type="number"
          min="1"
          bind:value={clip.transition.duration_frames}
        /></label
      >{/if}
  </details>
  <button type="button" class="delete glass-pill" onclick={onDelete}>クリップを削除</button>
</div>

<style>
  .inspector {
    display: grid;
    gap: 12px;
  }
  h3 {
    margin: 0;
    font-size: 1rem;
  }
  label {
    display: grid;
    gap: 4px;
    font-size: 0.78rem;
    color: rgba(var(--theme-rgb-light-slate), 0.9);
    min-width: 0;
  }
  input,
  textarea,
  select {
    width: 100%;
    min-width: 0;
    box-sizing: border-box;
    border: 1px solid rgba(var(--theme-rgb-white), 0.16);
    border-radius: 8px;
    padding: 8px;
    color: var(--theme-color-white);
    background: rgba(var(--theme-rgb-black), 0.3);
    font: inherit;
  }
  input[type='color'] {
    height: 36px;
    padding: 3px;
  }
  input[type='checkbox'] {
    width: auto;
  }
  .check {
    display: flex;
    align-items: center;
  }
  .pair {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .keyframe {
    display: grid;
    grid-template-columns: 1.2fr 1fr 1fr auto;
    gap: 4px;
    align-items: end;
    margin-bottom: 8px;
  }
  details {
    border-top: 1px solid rgba(var(--theme-rgb-white), 0.12);
    padding-top: 12px;
  }
  details > :not(summary) {
    margin-top: 8px;
  }
  summary {
    cursor: pointer;
    font-weight: 600;
  }
  .hint,
  small {
    color: rgba(var(--theme-rgb-light-slate), 0.7);
    font-size: 0.75rem;
    line-height: 1.5;
    margin: 0;
  }
  button {
    cursor: pointer;
  }
  .segment-actions {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }
  .delete {
    color: var(--theme-status-danger);
  }
</style>
