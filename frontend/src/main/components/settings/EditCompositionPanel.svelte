<script lang="ts">
  import { Upload, ChevronRight } from 'lucide-svelte';
  import { addAsset, type Asset } from '../../api/editingProjects';
  import CompositionSequenceEditor from './CompositionSequenceEditor.svelte';
  import type { CompositionSettings, EditSlot } from './editComposition';
  let {
    form = $bindable(),
    assets = $bindable([]),
    capability,
    disabled = false,
    uploading = $bindable(false),
  }: {
    form: CompositionSettings;
    assets: Asset[];
    capability: 'available' | 'unavailable' | 'unknown';
    disabled?: boolean;
    uploading?: boolean;
  } = $props();
  let slot = $state<EditSlot>('opening');
  let assetMessage = $state('');
  let assetError = $state('');
  const slots: { id: EditSlot; label: string }[] = [
    { id: 'opening', label: 'オープニング' },
    { id: 'between_battles', label: 'バトル間' },
    { id: 'ending', label: 'エンディング' },
  ];
  const total = $derived(form.opening.length + form.between_battles.length + form.ending.length);
  async function register(input: HTMLInputElement): Promise<void> {
    const file = input.files?.[0];
    if (!file || uploading || disabled) return;
    uploading = true;
    assetError = '';
    assetMessage = '';
    try {
      const asset = await addAsset(file);
      assets = [...assets.filter((item) => item.id !== asset.id), asset];
      assetMessage = `「${asset.name}」を登録しました。素材の選択欄から使えます。`;
    } catch (cause) {
      assetError = cause instanceof Error ? cause.message : '素材を登録できませんでした。';
    } finally {
      uploading = false;
      input.value = '';
    }
  }
</script>

<section class="inline-composition" aria-label="編集方法と動画の構成">
  <h3>編集方法</h3>
  <p class="intro">これから作成する動画に適用します。保存済みの編集プロジェクトは変わりません。</p>
  <fieldset disabled={disabled || uploading} class="method-fields">
    <legend class="sr-only">編集方法の設定</legend>
    <label class="toggle-row autosave"
      ><span><strong>手動編集の変更を自動保存する</strong></span><input
        type="checkbox"
        bind:checked={form.autosave}
      /></label
    >
  </fieldset>
  <details class="setting-group">
    <summary
      ><span class="group-title">動画の構成</span><span class="group-summary"
        >{total ? `${total} 件の素材` : 'バトルのみ'}</span
      ><ChevronRight size={16} /></summary
    >
    <div class="group-content">
      <div class="composition-intro">
        <p>バトルの前後や間に、画像・動画・音源を入れられます。</p>
        <label class="asset-register glass-pill"
          ><Upload size={14} />素材を登録<input
            aria-label="画像・動画・音源を登録"
            type="file"
            accept="image/*,video/*,audio/*"
            disabled={disabled || uploading}
            onchange={(event) => void register(event.currentTarget)}
          /></label
        >
      </div>
      {#if assetError}<p class="asset-error" role="alert">{assetError}</p>{/if}{#if assetMessage}<p
          class="asset-message"
          role="status"
        >
          {assetMessage}
        </p>{/if}
      <div class="slot-tabs" aria-label="素材を入れる区間">
        {#each slots as entry}<button
            type="button"
            class:active={slot === entry.id}
            aria-pressed={slot === entry.id}
            onclick={() => (slot = entry.id)}
            >{entry.label}<small>{form[entry.id].length}</small></button
          >{/each}
      </div>
      <p class="slot-description">
        {slot === 'opening'
          ? '最初のバトルの前に再生します。'
          : slot === 'ending'
            ? '最後のバトルの後に再生します。'
            : '各バトルの間に、同じ構成を挿入します。'}
      </p>
      {#key slot}<CompositionSequenceEditor
          bind:items={form[slot]}
          {assets}
          {slot}
          disabled={disabled || uploading}
        />{/key}
      <p class="asset-note">
        登録した素材はアプリに保存されます。設定をキャンセルしても素材は残ります。
      </p>
    </div>
  </details>
  <details class="setting-group">
    <summary
      ><span class="group-title">デス区間</span><span class="group-summary"
        >{form.death_mode === 'keep'
          ? 'そのまま'
          : form.death_mode === 'cut'
            ? 'カット'
            : `${form.death_speed} 倍速`}</span
      ><ChevronRight size={16} /></summary
    >
    <div class="group-content">
      <p class="death-intro">デスした瞬間は残し、その直後から操作に戻るまでを処理します。</p>
      <fieldset disabled={disabled || uploading} class="death-fields">
        <legend class="sr-only">デス区間の設定</legend><label
          >処理方法<select bind:value={form.death_mode}
            ><option value="keep">そのまま</option><option
              value="cut"
              disabled={capability !== 'available'}>カット</option
            ><option value="speed" disabled={capability !== 'available'}>早送り</option></select
          ></label
        >{#if form.death_mode === 'speed'}<label
            >早送りの倍率<input
              type="number"
              min="1.1"
              max="32"
              step="0.1"
              bind:value={form.death_speed}
            /></label
          >{/if}
      </fieldset>
      <p class="capability">
        {capability === 'available'
          ? '自動検出を利用できます。区間を検出できなかった場合は、そのまま残します。'
          : capability === 'unavailable'
            ? 'デス区間の自動検出は利用できません。手動編集でカットや早送りができます。'
            : '自動検出の利用可否を確認できませんでした。手動編集でカットや早送りができます。'}
      </p>
    </div>
  </details>
</section>

<style>
  .inline-composition {
    text-align: left;
    margin-bottom: 24px;
    padding-bottom: 24px;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.12);
    min-width: 0;
  }
  .inline-composition h3 {
    font-size: 16px;
    margin: 0 0 10px;
    font-weight: 600;
    color: var(--theme-color-white);
  }
  .intro,
  .composition-intro p,
  .slot-description,
  .death-intro,
  .capability,
  .asset-note {
    font-size: 11px;
    line-height: 1.8;
    color: rgba(var(--theme-rgb-light-slate), 0.7);
    margin: 0;
  }
  .method-fields {
    border: 0;
    padding: 0;
    margin: 16px 0 24px;
    min-width: 0;
  }
  .toggle-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 12px 0;
  }
  .toggle-row > span {
    display: grid;
    gap: 8px;
  }
  .toggle-row strong {
    font-size: 13px;
    font-weight: 500;
    color: var(--theme-color-white);
  }
  .toggle-row input {
    width: 18px;
    height: 18px;
    accent-color: var(--theme-accent-color);
    flex: none;
  }
  .autosave {
    padding-top: 8px;
  }
  .autosave strong {
    font-size: 12px;
    color: rgba(var(--theme-rgb-light-slate), 0.8);
  }
  .setting-group {
    border: 1px solid rgba(var(--theme-rgb-white), 0.12);
    border-radius: 10px;
    margin-top: 12px;
    background: rgba(var(--theme-rgb-black), 0.08);
  }
  .setting-group > summary {
    list-style: none;
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 16px;
    cursor: pointer;
  }
  .setting-group > summary::-webkit-details-marker {
    display: none;
  }
  .group-title {
    font-size: 13px;
    color: var(--theme-color-white);
    font-weight: 500;
  }
  .group-summary {
    margin-left: auto;
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.65);
  }
  .setting-group > summary :global(svg) {
    color: rgba(var(--theme-rgb-light-slate), 0.6);
  }
  .setting-group[open] > summary :global(svg) {
    transform: rotate(90deg);
  }
  .setting-group[open] > summary {
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.08);
  }
  .group-content {
    padding: 16px;
  }
  .composition-intro {
    display: flex;
    align-items: center;
    gap: 12px;
    justify-content: space-between;
    margin-bottom: 16px;
  }
  .asset-register {
    position: relative;
    display: flex;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
    font-size: 10px;
    padding: 8px 10px;
    cursor: pointer;
  }
  .asset-register input {
    position: absolute;
    width: 1px;
    height: 1px;
    opacity: 0;
  }
  .asset-register:focus-within {
    outline: 2px solid var(--theme-accent-color);
  }
  .slot-tabs {
    display: flex;
    gap: 4px;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.12);
    margin-bottom: 12px;
  }
  .slot-tabs button {
    flex: 1;
    display: flex;
    justify-content: center;
    gap: 8px;
    align-items: center;
    font: inherit;
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.7);
    background: none;
    border: 0;
    border-bottom: 2px solid transparent;
    padding: 12px 4px;
    cursor: pointer;
  }
  .slot-tabs button.active {
    color: var(--theme-accent-color);
    border-bottom-color: var(--theme-accent-color);
  }
  .slot-tabs small {
    font-size: 10px;
    opacity: 0.7;
  }
  .slot-description {
    margin-bottom: 16px;
  }
  .asset-note {
    margin-top: 16px;
    font-size: 10px;
  }
  .asset-error {
    color: var(--theme-status-danger);
    font-size: 11px;
  }
  .asset-message {
    color: var(--theme-status-success);
    font-size: 11px;
  }
  .death-fields {
    display: flex;
    gap: 16px;
    border: 0;
    padding: 0;
    margin: 16px 0;
  }
  .death-fields label {
    display: grid;
    gap: 8px;
    font-size: 12px;
    color: rgba(var(--theme-rgb-light-slate), 0.8);
    flex: 1;
  }
  .death-fields select,
  .death-fields input {
    width: 100%;
    box-sizing: border-box;
    min-width: 0;
    padding: 10px 12px;
    border: 1px solid rgba(var(--theme-rgb-white), 0.15);
    border-radius: 8px;
    background: rgba(var(--theme-rgb-black), 0.2);
    color: var(--theme-color-white);
    font: inherit;
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
  }
  summary:focus-visible,
  button:focus-visible,
  input:focus-visible,
  select:focus-visible {
    outline: 2px solid var(--theme-accent-color);
    outline-offset: 2px;
  }
  @media (max-width: 640px) {
    .group-content {
      padding: 12px;
    }
    .composition-intro {
      flex-wrap: wrap;
    }
    .toggle-row strong {
      font-size: 12px;
    }
    .slot-tabs button {
      font-size: 10px;
      gap: 4px;
    }
    .group-summary {
      font-size: 10px;
    }
  }
</style>
