<script lang="ts">
  import { ArrowDown, ArrowUp, Image, Music2, Plus, Trash2, Film } from 'lucide-svelte';
  import type { Asset } from '../../api/editingProjects';
  import type { EditSlot, SequenceItem } from './editComposition';
  let {
    items = $bindable([]),
    assets,
    slot,
    disabled = false,
  }: {
    items: SequenceItem[];
    assets: Asset[];
    slot: EditSlot;
    disabled?: boolean;
  } = $props();
  let selected = $state(0);
  let item = $derived(items[Math.min(selected, items.length - 1)]);
  let visual = $derived(assets.find((asset) => asset.id === item?.visual_asset_id));
  function add(): void {
    items.push({
      visual_asset_id: null,
      audio_asset_id: null,
      duration_seconds: null,
      visual_volume: 1,
      audio_volume: 1,
      transition: null,
      transition_seconds: 0.5,
    });
    selected = items.length - 1;
  }
  function move(step: -1 | 1): void {
    const from = Math.min(selected, items.length - 1);
    if (from + step < 0 || from + step >= items.length) return;
    const [moving] = items.splice(from, 1);
    items.splice(from + step, 0, moving);
    selected = from + step;
  }
  function remove(): void {
    items.splice(Math.min(selected, items.length - 1), 1);
    selected = Math.max(0, Math.min(selected, items.length - 1));
  }
</script>

<div class="sequence-editor">
  <div class="sequence-list">
    <div class="list-heading"><span>再生する順番</span><span>{items.length} / 30</span></div>
    {#each items as entry, index (entry)}
      {@const media = assets.find((asset) => asset.id === entry.visual_asset_id)}
      {@const audio = assets.find((asset) => asset.id === entry.audio_asset_id)}
      <button
        type="button"
        class="sequence-item glass-card"
        class:active={item === entry}
        aria-pressed={item === entry}
        {disabled}
        onclick={() => (selected = index)}
      >
        <span class="item-number">{index + 1}</span>
        <span class="item-icon"
          >{#if media?.kind === 'video'}<Film size={18} />{:else if media}<Image
              size={18}
            />{:else if audio}<Music2 size={18} />{:else}<Plus size={18} />{/if}</span
        >
        <span class="item-copy"
          ><strong>{media?.name ?? audio?.name ?? '素材を選択'}</strong><small
            >{entry.duration_seconds === null
              ? '長さは自動'
              : `${entry.duration_seconds} 秒`}{audio && media ? ' ／ 音源あり' : ''}</small
          ></span
        >
      </button>
    {/each}
    <button
      class="add-item glass-pill"
      type="button"
      disabled={disabled || items.length >= 30}
      onclick={add}><Plus size={16} />素材の組み合わせを追加</button
    >
    <p class="list-note">画像・動画と音源を、同じ区間で組み合わせられます。</p>
  </div>
  <div class="item-editor">
    {#if item}
      <div class="item-heading">
        <h4>素材 {Math.min(selected, items.length - 1) + 1}</h4>
        <div class="item-actions">
          <button
            type="button"
            class="glass-icon-button"
            aria-label="素材を前へ"
            title="前へ"
            disabled={disabled || items.indexOf(item) === 0}
            onclick={() => move(-1)}><ArrowUp size={16} /></button
          >
          <button
            type="button"
            class="glass-icon-button"
            aria-label="素材を後ろへ"
            title="後ろへ"
            disabled={disabled || items.indexOf(item) === items.length - 1}
            onclick={() => move(1)}><ArrowDown size={16} /></button
          >
          <button
            type="button"
            class="glass-icon-button remove"
            aria-label="構成から素材を外す"
            title="構成から外す"
            {disabled}
            onclick={remove}><Trash2 size={16} /></button
          >
        </div>
      </div>
      <fieldset {disabled}>
        <legend class="sr-only">素材の設定</legend>
        <div class="media-pair">
          <div class="visual-preview">
            {#if visual?.kind === 'image'}<img
                src={visual.url}
                alt={visual.name}
              />{:else if visual?.kind === 'video'}<!-- svelte-ignore a11y_media_has_caption --><video
                src={visual.url}
                controls
                preload="metadata"
              ></video>{:else}<Image size={28} /><span>画像・動画なし</span>{/if}
          </div>
          <div class="media-fields">
            <label
              >画像・動画<select
                value={item.visual_asset_id ?? ''}
                onchange={(event) => (item.visual_asset_id = event.currentTarget.value || null)}
                ><option value={null}>なし</option
                >{#each assets.filter((asset) => asset.kind !== 'audio') as asset}<option
                    value={asset.id}>{asset.name}</option
                  >{/each}</select
              ></label
            >
            <label
              >長さ（秒）<input
                type="number"
                min="0.05"
                max="3600"
                step="0.05"
                placeholder="自動"
                value={item.duration_seconds ?? ''}
                oninput={(event) =>
                  (item.duration_seconds = Number.isNaN(event.currentTarget.valueAsNumber)
                    ? null
                    : event.currentTarget.valueAsNumber)}
              /></label
            >
            <p>空欄にすると自動で決まります。</p>
          </div>
        </div>
        <div class="sound-fields">
          <label
            >追加音源<select
              value={item.audio_asset_id ?? ''}
              onchange={(event) => (item.audio_asset_id = event.currentTarget.value || null)}
              ><option value={null}>なし</option
              >{#each assets.filter((asset) => asset.kind === 'audio') as asset}<option
                  value={asset.id}>{asset.name}</option
                >{/each}</select
            ></label
          >
          <div class="pair">
            <label
              >動画の音量（倍）<input
                type="number"
                min="0"
                max="4"
                step="0.05"
                bind:value={item.visual_volume}
                required
              /></label
            ><label
              >追加音源の音量（倍）<input
                type="number"
                min="0"
                max="4"
                step="0.05"
                bind:value={item.audio_volume}
                required
              /></label
            >
          </div>
        </div>
        <div class="pair transition-fields">
          <label
            >トランジション<select
              value={item.transition ?? ''}
              onchange={(event) =>
                (item.transition = (event.currentTarget.value ||
                  null) as SequenceItem['transition'])}
              ><option value="">なし</option><option value="dissolve">ディゾルブ</option><option
                value="fade">フェード</option
              ><option value="wipe_left">左にワイプ</option><option value="wipe_right"
                >右にワイプ</option
              ></select
            ></label
          >{#if item.transition}<label
              >トランジションの長さ（秒）<input
                type="number"
                min="0.05"
                max="10"
                step="0.05"
                bind:value={item.transition_seconds}
                required
              /></label
            >{/if}
        </div>
      </fieldset>
    {:else}
      <div class="empty-sequence">
        <Film size={36} />
        <h4>
          {slot === 'between_battles'
            ? 'バトルをそのままつなぎます'
            : slot === 'opening'
              ? '最初のバトルから始まります'
              : '最後のバトルで終わります'}
        </h4>
        <p>素材を追加すると、この区間に画像・動画・音源を入れられます。</p>
        <button class="glass-pill" type="button" {disabled} onclick={add}
          ><Plus size={16} />素材を追加</button
        >
      </div>
    {/if}
  </div>
</div>

<style>
  .sequence-editor {
    display: grid;
    grid-template-columns: 240px minmax(0, 1fr);
    gap: 24px;
    align-items: start;
  }
  .sequence-list {
    display: grid;
    gap: 8px;
  }
  .list-heading {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.65);
    margin-bottom: 4px;
  }
  .sequence-item {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 12px 8px;
    min-width: 0;
    text-align: left;
    color: var(--theme-color-white);
    font: inherit;
    box-shadow: none;
    border-radius: 8px;
    background: rgba(var(--theme-rgb-white), 0.025);
    border: 1px solid rgba(var(--theme-rgb-white), 0.1);
    cursor: pointer;
  }
  .sequence-item.active {
    background: rgba(var(--theme-rgb-accent), 0.07);
    border-color: rgba(var(--theme-rgb-accent), 0.5);
  }
  .item-number {
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.65);
    width: 16px;
    text-align: center;
  }
  .item-icon {
    color: var(--theme-accent-color);
    display: flex;
  }
  .item-copy {
    display: grid;
    gap: 4px;
    min-width: 0;
  }
  .item-copy strong {
    font-size: 12px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 500;
  }
  .item-copy small,
  .list-note {
    font-size: 11px;
    line-height: 1.6;
    color: rgba(var(--theme-rgb-light-slate), 0.65);
  }
  .list-note {
    margin: 4px 0;
  }
  .add-item {
    display: flex;
    gap: 6px;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    padding: 10px 4px;
    margin-top: 4px;
  }
  .item-editor {
    border: 1px solid rgba(var(--theme-rgb-white), 0.1);
    border-radius: 12px;
    padding: 16px;
    background: rgba(var(--theme-rgb-black), 0.13);
    min-width: 0;
  }
  .item-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 16px;
  }
  .item-heading h4 {
    color: var(--theme-color-white);
    font-size: 13px;
    margin: 0;
  }
  .item-actions {
    display: flex;
    gap: 4px;
  }
  .item-actions button {
    width: 28px;
    height: 28px;
    display: grid;
    place-items: center;
    min-width: 0;
    padding: 0;
    border-radius: 6px;
    box-shadow: none;
  }
  .remove {
    color: var(--theme-status-danger);
  }
  fieldset {
    margin: 0;
    padding: 0;
    border: 0;
    display: grid;
    gap: 16px;
    min-width: 0;
  }
  label {
    display: grid;
    gap: 8px;
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.8);
  }
  input,
  select {
    box-sizing: border-box;
    width: 100%;
    min-width: 0;
    padding: 10px 8px;
    font: inherit;
    font-size: 12px;
    color: var(--theme-color-white);
    border: 1px solid rgba(var(--theme-rgb-white), 0.15);
    border-radius: 8px;
    background: rgba(var(--theme-rgb-black), 0.25);
  }
  .media-pair {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 16px;
  }
  .visual-preview {
    aspect-ratio: 16/10;
    background: rgba(var(--theme-rgb-black), 0.35);
    border: 1px solid rgba(var(--theme-rgb-white), 0.07);
    border-radius: 8px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 12px;
    color: rgba(var(--theme-rgb-light-slate), 0.4);
    font-size: 11px;
    overflow: hidden;
  }
  .visual-preview img,
  .visual-preview video {
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
  .media-fields {
    display: grid;
    gap: 12px;
  }
  .media-fields p {
    margin: 0;
    font-size: 10px;
    color: rgba(var(--theme-rgb-light-slate), 0.6);
  }
  .sound-fields {
    display: grid;
    gap: 16px;
    padding: 16px 0;
    border-top: 1px solid rgba(var(--theme-rgb-white), 0.08);
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.08);
  }
  .pair {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
  }
  .empty-sequence {
    min-height: 300px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    gap: 16px;
    padding: 24px;
    color: rgba(var(--theme-rgb-light-slate), 0.65);
  }
  .empty-sequence h4 {
    font-size: 14px;
    font-weight: 500;
    color: var(--theme-color-white);
    margin: 0;
  }
  .empty-sequence p {
    font-size: 12px;
    line-height: 1.8;
    margin: 0;
  }
  .empty-sequence button {
    display: flex;
    gap: 8px;
    align-items: center;
    font-size: 12px;
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
  }
  button:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
  button:focus-visible,
  input:focus-visible,
  select:focus-visible {
    outline: 2px solid var(--theme-accent-color);
    outline-offset: 2px;
  }
  @media (max-width: 900px) {
    .sequence-editor {
      grid-template-columns: 200px minmax(0, 1fr);
      gap: 16px;
    }
    .media-pair {
      grid-template-columns: 1fr;
    }
    .visual-preview {
      aspect-ratio: 16/7;
    }
  }
  @media (max-width: 640px) {
    .sequence-editor {
      grid-template-columns: 1fr;
      gap: 16px;
    }
    .sequence-list {
      gap: 6px;
    }
    .visual-preview {
      aspect-ratio: 16/9;
    }
    .pair {
      gap: 12px;
    }
    .item-editor {
      padding: 12px;
    }
    .empty-sequence {
      min-height: 220px;
      padding: 16px;
    }
  }
</style>
