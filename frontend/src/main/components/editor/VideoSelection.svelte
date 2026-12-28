<script lang="ts">
  export interface VideoChoice {
    number?: number;
    id: string;
    name: string;
    day?: string | null;
    slot?: string | null;
    match?: string | null;
    result_url?: string | null;
    kill?: number | null;
    death?: number | null;
    special?: number | null;
  }
  let {
    videos,
    selected = [],
    disabled = false,
    onSelect,
    onDelete,
  }: {
    videos: VideoChoice[];
    selected?: string[];
    disabled?: boolean;
    onSelect: (ids: string[]) => void;
    onDelete: (video: VideoChoice) => void;
  } = $props();
  const groups = $derived.by(() => {
    const result = new Map<string, { label: string; videos: VideoChoice[] }>();
    for (const video of videos) {
      const key = JSON.stringify([video.day, video.slot, video.match]);
      if (!result.has(key))
        result.set(key, {
          label: `${video.day ?? '日付不明'}　${video.slot ? `${video.slot.slice(0, 5)}〜${String((Number(video.slot.slice(0, 2)) + 2) % 24).padStart(2, '0')}:${video.slot.slice(3, 5)}` : '時間不明'} ／ ${video.match ?? 'マッチ不明'}`,
          videos: [],
        });
      result.get(key)!.videos.push(video);
    }
    return [...result.values()];
  });
  const available = $derived(videos.map((video) => video.id));
  function toggle(ids: string[], input: HTMLInputElement): void {
    const checked = input.checked;
    input.checked = ids.every((id) => selected.includes(id));
    input.indeterminate = !input.checked && ids.some((id) => selected.includes(id));
    onSelect(
      checked ? [...new Set([...selected, ...ids])] : selected.filter((id) => !ids.includes(id))
    );
  }
</script>

<div class="video-selection">
  <div class="selection-summary">
    <label
      ><input
        type="checkbox"
        disabled={disabled || !available.length}
        checked={available.length > 0 && available.every((id) => selected.includes(id))}
        indeterminate={available.some((id) => selected.includes(id)) &&
          !available.every((id) => selected.includes(id))}
        onchange={(event) => toggle(available, event.currentTarget)}
      /> すべて選択</label
    ><span>{selected.length} / {available.length} 本</span>
  </div>
  <div class="video-groups">
    {#each groups as group}
      {@const ids = group.videos.map((video) => video.id)}
      <section class="video-group">
        <label class="group-title"
          ><input
            type="checkbox"
            disabled={disabled || !ids.length}
            checked={ids.length > 0 && ids.every((id) => selected.includes(id))}
            indeterminate={ids.some((id) => selected.includes(id)) &&
              !ids.every((id) => selected.includes(id))}
            onchange={(event) => toggle(ids, event.currentTarget)}
          /><span>{group.label}</span><small>{group.videos.length} 本</small></label
        >
        {#each group.videos as video}
          <div class="video-row" class:included={selected.includes(video.id)}>
            <label
              ><input
                type="checkbox"
                value={video.id}
                checked={selected.includes(video.id)}
                onchange={(event) => toggle([video.id], event.currentTarget)}
                {disabled}
              /><span class="video-content"
                >{#if video.result_url}<img
                    src={video.result_url}
                    alt="リザルト"
                    loading="lazy"
                  />{/if}<span
                  ><small>第 {video.number ?? group.videos.indexOf(video) + 1} 試合</small><strong
                    >{video.name}</strong
                  >{#if 'kill' in video || 'death' in video || 'special' in video}<small
                      >K {video.kill ?? '—'} ／ D {video.death ?? '—'} ／ SP {video.special ??
                        '—'}</small
                    >{/if}</span
                ></span
              ></label
            >
            <button
              type="button"
              {disabled}
              aria-label={video.name + 'の元録画を削除'}
              onclick={() => onDelete(video)}>元録画を削除</button
            >
          </div>
        {/each}
      </section>
    {/each}
  </div>
</div>

<style>
  .video-selection {
    min-height: 0;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .selection-summary {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    font-size: 12px;
  }
  .selection-summary label,
  .group-title,
  .video-row label {
    display: flex;
    gap: 9px;
    align-items: center;
  }
  input {
    accent-color: var(--theme-accent-color);
    flex: none;
  }
  .video-groups {
    overflow: auto;
    min-height: 0;
  }
  .video-group {
    margin-bottom: 14px;
  }
  .group-title {
    padding: 9px 4px;
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.8);
    line-height: 1.6;
  }
  .group-title span {
    flex: 1;
  }
  .group-title small {
    white-space: nowrap;
  }
  .video-row {
    border: 1px solid rgba(var(--theme-rgb-white), 0.08);
    border-radius: 8px;
    margin: 5px 0;
    padding: 10px;
  }
  .video-row.included {
    border-color: rgba(var(--theme-rgb-accent), 0.2);
    background: rgba(var(--theme-rgb-accent), 0.035);
  }
  .video-content {
    display: flex;
    gap: 10px;
    align-items: center;
    min-width: 0;
    flex: 1;
  }
  .video-content img {
    width: 88px;
    aspect-ratio: 16/9;
    object-fit: cover;
    border-radius: 4px;
  }
  .video-content strong {
    font-size: 12px;
    font-weight: 500;
    overflow-wrap: anywhere;
    display: block;
  }
  .video-content small {
    display: block;
    margin-top: 5px;
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.75);
  }
  .video-row button {
    margin-top: 8px;
    padding: 5px 8px;
    font-size: 11px;
    color: var(--theme-accent-color);
    border: 1px solid rgba(var(--theme-rgb-accent), 0.3);
    border-radius: 6px;
    background: transparent;
  }
</style>
