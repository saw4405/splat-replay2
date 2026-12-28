<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { X, Undo2, Redo2, ChevronDown, Plus } from 'lucide-svelte';
  import BaseDialog from '../../../common/components/BaseDialog.svelte';
  import ConfirmDialog from '../../../common/components/ConfirmDialog.svelte';
  import {
    addAsset,
    previewSelection,
    resetWorkspace,
    deleteRecording,
    listRecordingGroups,
    exportProject,
    getProject,
    getUploadSettings,
    resolveProjectUpload,
    saveProject,
    uploadProject,
    type Asset,
    type Clip,
    type Project,
    type Track,
    type UploadSettings,
  } from '../../api/editingProjects';
  import {
    formatTime,
    duplicateClips,
    newClip,
    newTrack,
    moveClipsAcrossTracks,
    placeClip,
    rippleDelete,
    snapMoveDelta,
    splitClip,
    trimClip,
    trackEnd,
  } from '../../editor/timeline';
  import { hasValidClipTiming, syncLinkedCaptions } from '../../editor/captions';
  import VideoSelection, { type VideoChoice } from './VideoSelection.svelte';
  import ClipInspector from './ClipInspector.svelte';
  import ClipWaveform from './ClipWaveform.svelte';
  import CompositionPreview from './CompositionPreview.svelte';

  interface Props {
    open?: boolean;
  }
  let { open = $bindable(false) }: Props = $props();
  let deleteTarget = $state<VideoChoice | null>(null);
  let deleteOpen = $state(false);
  let recordings = $state<VideoChoice[]>([]);
  let recordingError = $state('');
  let recordingsLoading = $state(false);
  let recordingsRequest = 0;
  async function loadRecordings(): Promise<void> {
    const request = ++recordingsRequest;
    recordingError = '';
    recordingsLoading = true;
    try {
      const result = await listRecordingGroups();
      if (request !== recordingsRequest) return;
      recordings = result.groups.flatMap((group) =>
        group.recordings.map((video, index) => ({
          ...video,
          name: video.filename,
          number: index + 1,
          day: group.day,
          slot: group.slot,
          match: group.match,
        }))
      );
    } catch (cause) {
      if (request === recordingsRequest) recordingError = message(cause);
    } finally {
      if (request === recordingsRequest) recordingsLoading = false;
    }
  }
  let project = $state<Project | null>(null);
  const assets = $derived(project?.assets ?? []);
  let libraryTab = $state<'battles' | 'assets'>('battles');
  let narrowPanel = $state<'none' | 'library' | 'inspector'>('none');
  let selectedCaptionId = $state('');
  let outputOpen = $state(false);
  let addMenu = $state<HTMLDetailsElement>();
  function closeAddMenu(): void {
    if (addMenu) addMenu.open = false;
  }
  let outputTrigger: HTMLElement | null = null;
  let selectedTrackId = $state('');
  let selectedClipId = $state('');
  let selectedIds = $state<string[]>([]);
  const hasClips = $derived(project?.timeline.tracks.some((track) => track.clips.length));
  const selectedBattleIds = $derived(
    project?.battles.filter((battle) => battle.selected).map((battle) => battle.id) ?? []
  );
  let playhead = $state(0);
  let timelineZoom = $state(1);
  let compactTimeline = $state(false);
  $effect(() => {
    const query = window.matchMedia('(max-width: 900px)');
    const update = (): void => {
      compactTimeline = query.matches;
    };
    update();
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  });
  let snapping = $state(true);
  let history: string[] = [];
  let historyProjectId = '';
  let historyIndex = $state(-1);
  let historyCount = $state(0);
  let dragging = $state(false);
  let dragState: {
    x: number;
    width: number;
    total: number;
    starts: { trackId: string; clipId: string; frame: number }[];
  } | null = null;
  let previewAssetId = $state('');
  let soloTrackId = $state('');
  let savedContent = $state('');
  let busy = $state(false);
  let openRequest = 0;
  let loading = $state(false);
  let error = $state('');
  let notice = $state('');
  let activity = $state('');
  let leaveOpen = $state(false);
  let confirmOpen = $state(false);
  let filename = $derived(
    `${
      (project?.title ?? '')
        .replace(/[<>:"/\\|?*]/g, '-')
        .replace(/[. ]+$/g, '')
        .trim() || '動画'
    }.mp4`
  );
  const subtitleMode = 'separate';
  const crf = 20;
  let outputWidth = $state(1920);
  let outputHeight = $state(1080);
  let outputFps = $state(60);
  let uploadSettings = $state<UploadSettings | null>(null);
  let uploadTitle = $state('');
  let uploadTags = $state('');
  let privacy = $state<UploadSettings['privacy_status']>('private');
  let opened = false;
  let failedContent = $state('');
  let selectedTrack = $derived(
    project?.timeline.tracks.find((track) => track.id === selectedTrackId) ?? null
  );
  let selectedClip = $derived(
    selectedTrack?.clips.find((clip) => clip.id === selectedClipId) ?? null
  );
  let selectedCaption = $derived(
    project?.timeline.captions.find((caption) => caption.id === selectedCaptionId) ?? null
  );
  let totalFrames = $derived(
    Math.max(
      (project?.timeline.fps ?? 60) * 10,
      ...(project?.timeline.tracks.map(trackEnd) ?? []),
      ...(project?.timeline.markers.map((marker) => marker.frame) ?? []),
      ...(project?.timeline.captions.map((caption) => caption.end_frame) ?? [])
    )
  );
  function serialize(value: Project): string {
    return JSON.stringify({
      title: value.title,
      timeline: value.timeline,
      selected: value.battles.filter((battle) => battle.selected).map((battle) => battle.id),
    });
  }
  let content = $derived(project ? serialize(project) : '');
  let dirty = $derived(Boolean(project && content !== savedContent));

  async function showOutput(event: MouseEvent): Promise<void> {
    outputTrigger = event.currentTarget as HTMLElement;
    outputOpen = true;
    await tick();
    document
      .querySelector<HTMLInputElement>('[aria-labelledby="editor-output-title"] input')
      ?.focus();
  }
  function closeOutput(): void {
    outputOpen = false;
    void tick().then(() => outputTrigger?.focus());
  }
  function message(cause: unknown): string {
    return cause instanceof Error ? cause.message : '操作に失敗しました';
  }
  $effect(() => {
    if (open && !opened) {
      opened = true;
      untrack(() => {
        void loadRecordings();
        void openProject('workspace');
      });
    }
    if (!open && opened) {
      opened = false;
      openRequest++;
      recordingsRequest++;
    }
  });
  $effect(() => {
    if (!open || !project?.autosave || !dirty || busy || content === failedContent) return;
    const timer = setTimeout(() => {
      void save();
    }, 1200);
    return () => clearTimeout(timer);
  });
  $effect(() => {
    const current = content;
    const projectId = project?.id ?? '';
    const moving = dragging;
    untrack(() => {
      if (!projectId) {
        historyProjectId = '';
        history = [];
        historyIndex = -1;
        historyCount = 0;
        return;
      }
      if (projectId !== historyProjectId) {
        historyProjectId = projectId;
        history = [current];
        historyIndex = 0;
        historyCount = 1;
        return;
      }
      if (!moving && current && history[historyIndex] !== current) {
        const previous = JSON.parse(history[historyIndex]) as Pick<Project, 'timeline'>;
        const next = JSON.parse(current) as Pick<Project, 'timeline'>;
        if (!hasValidClipTiming(next.timeline)) return;
        const captions = syncLinkedCaptions(previous.timeline, next.timeline);
        if (project && JSON.stringify(captions) !== JSON.stringify(next.timeline.captions)) {
          project.timeline.captions = captions;
          return;
        }
        history = [...history.slice(0, historyIndex + 1), current].slice(-100);
        historyIndex = history.length - 1;
        historyCount = history.length;
      }
    });
  });
  function restoreHistory(step: number): void {
    if (!project) return;
    const next = historyIndex + step;
    if (next < 0 || next >= history.length) return;
    const restored = JSON.parse(history[next]) as Pick<Project, 'title' | 'timeline'>;
    historyIndex = next;
    project.title = restored.title;
    project.timeline = restored.timeline;
    selectedIds = [];
    selectedClipId = '';
  }
  async function openProject(id: string): Promise<void> {
    const request = ++openRequest;
    loading = true;
    error = '';
    notice = '';
    try {
      const result = await getProject(id);
      if (request !== openRequest) return;
      project = result;
      savedContent = serialize(result);
      selectedTrackId = result.timeline.tracks[0]?.id ?? '';
      selectedClipId = '';
      selectedCaptionId = '';
      selectedIds = [];
      libraryTab = 'battles';
      soloTrackId = '';
      playhead = 0;
      previewAssetId = '';
      outputWidth = result.timeline.width;
      outputHeight = result.timeline.height;
      outputFps = result.timeline.fps;
      uploadSettings = null;
      uploadTitle = result.title;
      void getUploadSettings()
        .then((settings) => {
          if (request !== openRequest) return;
          uploadSettings = settings;
          privacy = settings.privacy_status;
          uploadTags = (settings.tags ?? []).join(', ');
          uploadTitle = settings.title || result.title;
        })
        .catch(() => {
          if (request !== openRequest) return;
          uploadSettings = null;
        });
    } catch (cause) {
      if (request === openRequest) error = message(cause);
    } finally {
      if (request === openRequest) loading = false;
    }
  }
  async function save(): Promise<boolean> {
    if (!project || busy) return false;
    busy = true;
    error = '';
    const snapshot = JSON.parse(JSON.stringify(project)) as Project;
    const snapshotContent = serialize(snapshot);
    try {
      const result = await saveProject(snapshot);
      if (project?.id === snapshot.id) {
        project.revision = result.revision;
        project.timeline_edited = result.timeline_edited;
        project.output = result.output;
        savedContent = snapshotContent;
      }
      failedContent = '';
      notice = '保存しました';
      return true;
    } catch (cause) {
      error = message(cause);
      failedContent = snapshotContent;
      return false;
    } finally {
      busy = false;
    }
  }
  function requestLeave(): void {
    if (busy) return;
    if (dirty) {
      if (project?.autosave) {
        void saveAndLeave();
        return;
      }
      leaveOpen = true;
      return;
    }
    leave();
  }
  function leave(): void {
    project = null;
    savedContent = '';
    error = '';
    notice = '';
    open = false;
  }
  async function saveAndLeave(): Promise<void> {
    if (!(await save()) || dirty) return;
    leaveOpen = false;
    leave();
  }
  function discardAndLeave(): void {
    leaveOpen = false;
    leave();
  }
  function replaceDraft(result: Project): void {
    failedContent = '';
    historyProjectId = '';
    project = result;
    if (!result.timeline.tracks.some((track) => track.id === selectedTrackId))
      selectedTrackId = result.timeline.tracks[0]?.id ?? '';
    selectedIds = [];
    selectedClipId = '';
    selectedCaptionId = '';
  }
  async function applySelection(ids: string[]): Promise<void> {
    if (!project || busy) return;
    busy = true;
    error = '';
    notice = '';
    try {
      replaceDraft(await previewSelection(project, ids));
    } catch (cause) {
      error = message(cause);
    } finally {
      busy = false;
    }
  }
  async function resetEditing(): Promise<void> {
    confirmOpen = false;
    if (!project || busy) return;
    busy = true;
    error = '';
    try {
      const result = await resetWorkspace(project.revision);
      replaceDraft(result);
      savedContent = serialize(result);
      playhead = 0;
      previewAssetId = '';
      uploadTitle = result.title;
      notice = '新しい編集を始めました';
    } catch (cause) {
      error = message(cause);
    } finally {
      busy = false;
    }
  }
  async function removeRecording(): Promise<void> {
    deleteOpen = false;
    if (!project || !deleteTarget || busy) return;
    busy = true;
    error = '';
    const id = deleteTarget.id;
    try {
      const draft = dirty
        ? selectedBattleIds.includes(id)
          ? await previewSelection(
              project,
              selectedBattleIds.filter((selected) => selected !== id)
            )
          : project
        : null;
      const result = await deleteRecording(id, project.revision);
      replaceDraft(
        draft
          ? {
              ...result,
              title: draft.title,
              timeline: draft.timeline,
              battles: draft.battles,
              assets: draft.assets.filter((asset) => asset.id !== id),
            }
          : result
      );
      savedContent = serialize(result);
      recordings = recordings.filter((item) => item.id !== id);
      if (previewAssetId === id) previewAssetId = '';
      notice = '元録画を削除しました';
    } catch (cause) {
      error = message(cause);
    } finally {
      busy = false;
      deleteTarget = null;
    }
  }
  function addTrack(kind: Track['kind']): void {
    if (!project) return;
    const track = newTrack(kind);
    project.timeline.tracks.push(track);
    selectedTrackId = track.id;
    selectedClipId = '';
  }
  function addToTimeline(asset: Asset | null): void {
    if (!project) return;
    const kind = asset?.kind === 'audio' ? 'audio' : 'video';
    let track =
      selectedTrack?.kind === kind && !selectedTrack.locked
        ? selectedTrack
        : project.timeline.tracks.find((item) => item.kind === kind && !item.locked);
    if (!track) {
      track = newTrack(kind);
      project.timeline.tracks.push(track);
    }
    const clip = newClip(asset, trackEnd(track), project.timeline.fps);
    track.clips.push(clip);
    selectedTrackId = track.id;
    selectedClipId = clip.id;
    selectedCaptionId = '';
    selectedIds = [clip.id];
    if (asset) previewAssetId = asset.id;
  }
  function placeAsset(asset: Asset, mode: 'insert' | 'overwrite'): void {
    if (!project) return;
    const kind = asset.kind === 'audio' ? 'audio' : 'video';
    if (!selectedTrack || selectedTrack.kind !== kind) {
      error = `挿入先の${kind === 'audio' ? '音声' : '映像'}トラックのクリップを選択してください`;
      return;
    }
    try {
      const clip = newClip(asset, Math.floor(playhead), project.timeline.fps);
      const previous = JSON.parse(JSON.stringify(project.timeline)) as Project['timeline'];
      const origins: Record<string, string[]> = {};
      const replacement = placeClip(selectedTrack, clip, mode, origins);
      project.timeline.tracks = project.timeline.tracks.map((track) =>
        track.id === replacement.id ? replacement : track
      );
      project.timeline.captions = syncLinkedCaptions(previous, project.timeline, origins);
      selectedTrackId = replacement.id;
      selectedClipId = clip.id;
      selectedIds = [clip.id];
      previewAssetId = asset.id;
      error = '';
    } catch (cause) {
      error = message(cause);
    }
  }
  function detachAudio(): void {
    if (
      !project ||
      !selectedClip ||
      selectedClip.kind !== 'video' ||
      !selectedTrack ||
      selectedTrack.locked
    )
      return;
    const original = selectedClip;
    const detached = JSON.parse(JSON.stringify(original)) as Clip;
    const groupId = original.group_id || crypto.randomUUID();
    original.group_id = groupId;
    detached.id = crypto.randomUUID();
    detached.group_id = groupId;
    detached.kind = 'audio';
    detached.name = `${original.name} 音声`;
    original.muted = true;
    const track = newTrack('audio');
    track.name = '分離した音声';
    track.clips = [detached];
    project.timeline.tracks.push(track);
    selectedIds = [original.id, detached.id];
    notice = '映像から音声を分離しました。両方のクリップはグループ化されています。';
  }
  function moveTrack(track: Track, direction: number): void {
    if (!project) return;
    const tracks = project.timeline.tracks;
    const index = tracks.findIndex((item) => item.id === track.id);
    const next = index + direction;
    if (index < 0 || next < 0 || next >= tracks.length) return;
    [tracks[index], tracks[next]] = [tracks[next], tracks[index]];
  }
  function soloTrack(track: Track): void {
    soloTrackId = soloTrackId === track.id ? '' : track.id;
    notice = soloTrackId
      ? `${track.name} だけをプレビューします`
      : 'すべてのトラックのプレビューを再開しました';
  }
  function selectClip(track: Track, clip: Clip, extend = false): void {
    if (!project) return;
    const related = clip.group_id
      ? project.timeline.tracks.flatMap((item) =>
          item.clips
            .filter((candidate) => candidate.group_id === clip.group_id)
            .map((candidate) => candidate.id)
        )
      : [clip.id];
    selectedIds = extend ? [...new Set([...selectedIds, ...related])] : related;
    selectedTrackId = track.id;
    selectedClipId = clip.id;
    selectedCaptionId = '';
    if (clip.asset_id) previewAssetId = clip.asset_id;
  }
  function deleteClip(): void {
    if (selectedTrack && !selectedTrack.locked) {
      selectedTrack.clips = selectedTrack.clips.filter((clip) => clip.id !== selectedClipId);
      selectedIds = selectedIds.filter((id) => id !== selectedClipId);
      selectedClipId = '';
    }
  }
  function deleteSelection(): void {
    if (!project) return;
    if (
      project.timeline.tracks.some(
        (track) => track.locked && track.clips.some((clip) => selectedIds.includes(clip.id))
      )
    ) {
      error = 'ロックされたトラックを解除してください';
      return;
    }
    for (const track of project.timeline.tracks)
      track.clips = track.clips.filter((clip) => !selectedIds.includes(clip.id));
    selectedIds = [];
    selectedClipId = '';
  }
  function splitSelected(): void {
    if (!selectedTrack || !selectedClip || selectedTrack.locked) return;
    try {
      const previous = JSON.parse(JSON.stringify(project?.timeline)) as Project['timeline'];
      const parts = splitClip(selectedClip, Math.floor(playhead));
      selectedTrack.clips = selectedTrack.clips.flatMap((clip) =>
        clip.id === selectedClipId ? parts : [clip]
      );
      if (project)
        project.timeline.captions = syncLinkedCaptions(previous, project.timeline, {
          [selectedClipId]: parts.map((part) => part.id),
        });
      selectedClipId = parts[1].id;
      selectedIds = [parts[1].id];
      error = '';
    } catch (cause) {
      error = message(cause);
    }
  }
  function deleteSelectedRipple(): void {
    if (!project || !selectedIds.length) return;
    try {
      const tracks = JSON.parse(JSON.stringify(project.timeline.tracks)) as Track[];
      const original = new Map(
        project.timeline.tracks.flatMap((track) => track.clips).map((clip) => [clip.id, clip])
      );
      for (const track of tracks) rippleDelete(track, new Set(selectedIds));
      const offsets = new Map<string, number>();
      for (const clip of tracks.flatMap((track) => track.clips)) {
        const before = original.get(clip.id);
        if (!clip.group_id || !before) continue;
        const offset = clip.start_frame - before.start_frame;
        const prior = offsets.get(clip.group_id);
        if (prior !== undefined && prior !== offset)
          throw new Error('グループの同期を保てないためリップル削除できません');
        offsets.set(clip.group_id, offset);
      }
      project.timeline.tracks = tracks;
      selectedIds = [];
      selectedClipId = '';
      error = '';
    } catch (cause) {
      error = message(cause);
    }
  }
  function duplicateSelected(): void {
    if (!project || !selectedIds.length) return;
    try {
      const duplicated = duplicateClips(project.timeline, selectedIds);
      project.timeline = duplicated.timeline;
      selectedIds = duplicated.ids;
      const found = project.timeline.tracks.find((track) =>
        track.clips.some((clip) => duplicated.ids.includes(clip.id))
      );
      selectedTrackId = found?.id ?? '';
      selectedClipId = found?.clips.find((clip) => duplicated.ids.includes(clip.id))?.id ?? '';
      error = '';
      notice = '選択したクリップを末尾に複製しました';
    } catch (cause) {
      error = message(cause);
    }
  }
  function groupSelected(group: boolean): void {
    if (!project) return;
    const selected = project.timeline.tracks.flatMap((track) =>
      track.clips
        .filter((clip) => selectedIds.includes(clip.id))
        .map((clip) => ({ clip, locked: track.locked }))
    );
    if (selected.some((item) => item.locked)) {
      error = 'ロックされたトラックを解除してください';
      return;
    }
    const groupId = group ? crypto.randomUUID() : null;
    selected.forEach(({ clip }) => {
      clip.group_id = groupId;
    });
    error = '';
  }
  let timingDrag: {
    x: number;
    width: number;
    total: number;
    id: string;
    edge: 'start' | 'end' | 'move';
    start: number;
    end: number;
    clip: Clip | null;
    track: Track | null;
    snapshot: string;
  } | null = null;
  let contextMenu = $state<{ x: number; y: number } | null>(null);
  let contextElement = $state<HTMLDivElement>();
  function beginTiming(
    event: PointerEvent,
    id: string,
    edge: 'start' | 'end' | 'move',
    clip: Clip | null = null,
    track: Track | null = null
  ): void {
    if (event.button !== 0 || busy || !project || track?.locked) return;
    event.stopPropagation();
    event.preventDefault();
    const target = event.currentTarget as HTMLElement;
    const lane = target.closest<HTMLElement>('.lane');
    const caption = project.timeline.captions.find((item) => item.id === id);
    if (!lane || (!clip && !caption)) return;
    if (clip && track) selectClip(track, clip);
    else {
      selectedCaptionId = id;
      selectedClipId = '';
      selectedIds = [];
    }
    timingDrag = {
      x: event.clientX,
      width: lane.clientWidth,
      total: totalFrames,
      id,
      edge,
      start: clip?.start_frame ?? caption!.start_frame,
      end: clip ? clip.start_frame + clip.duration_frames : caption!.end_frame,
      clip: clip ? (JSON.parse(JSON.stringify(clip)) as Clip) : null,
      track,
      snapshot: JSON.stringify(project.timeline),
    };
    target.setPointerCapture(event.pointerId);
    dragging = true;
  }
  function moveTiming(event: PointerEvent): void {
    const state = timingDrag;
    if (!state || !project || !state.width) return;
    const delta = Math.round(((event.clientX - state.x) / state.width) * state.total);
    if (state.clip && state.track) {
      try {
        const asset = assets.find((item) => item.id === state.clip!.asset_id);
        const next = trimClip(
          state.clip,
          state.edge === 'start' ? 'start' : 'end',
          (state.edge === 'start' ? state.start : state.end) + delta,
          asset?.duration_seconds
            ? Math.round(asset.duration_seconds * project.timeline.fps)
            : undefined
        );
        if (
          state.track.clips.some(
            (item) =>
              item.id !== next.id &&
              item.start_frame < next.start_frame + next.duration_frames &&
              item.start_frame + item.duration_frames > next.start_frame
          )
        )
          return;
        state.track.clips = state.track.clips.map((item) => (item.id === next.id ? next : item));
        error = '';
      } catch (cause) {
        error = message(cause);
      }
    } else {
      const caption = project.timeline.captions.find((item) => item.id === state.id);
      if (!caption) return;
      if (state.edge === 'move') {
        caption.start_frame = Math.max(0, state.start + delta);
        caption.end_frame = caption.start_frame + state.end - state.start;
      } else if (state.edge === 'start')
        caption.start_frame = Math.max(0, Math.min(state.end - 1, state.start + delta));
      else caption.end_frame = Math.max(state.start + 1, state.end + delta);
      caption.clip_id = null;
    }
  }
  function finishTiming(cancel = false): void {
    if (cancel && timingDrag && project)
      project.timeline = JSON.parse(timingDrag.snapshot) as Project['timeline'];
    timingDrag = null;
    dragging = false;
  }
  function seekTimeline(event: PointerEvent): void {
    if (
      (event.type === 'pointerdown' && event.button !== 0) ||
      (event.target as HTMLElement).closest('.clip,button')
    )
      return;
    const target = event.currentTarget as HTMLElement;
    const box = (
      target.closest('.timeline-canvas')?.querySelector('.lane') ?? target
    ).getBoundingClientRect();
    playhead = Math.max(
      0,
      Math.min(totalFrames, Math.round(((event.clientX - box.left) / box.width) * totalFrames))
    );
    target.setPointerCapture(event.pointerId);
  }
  function moveSeek(event: PointerEvent): void {
    const target = event.currentTarget as HTMLElement;
    if (target.hasPointerCapture(event.pointerId)) seekTimeline(event);
  }
  async function openClipMenu(
    event: MouseEvent,
    track?: Track,
    clip?: Clip,
    captionId?: string
  ): Promise<void> {
    event.preventDefault();
    if (busy) return;
    if (track && clip) selectClip(track, clip);
    else if (captionId) {
      selectedCaptionId = captionId;
      selectedClipId = '';
      selectedIds = [];
    }
    contextMenu = {
      x: Math.min(event.clientX, window.innerWidth - 230),
      y: Math.min(event.clientY, window.innerHeight - 205),
    };
    await tick();
    contextElement?.querySelector<HTMLButtonElement>('button')?.focus();
  }
  function captionKey(event: KeyboardEvent, id: string): void {
    if (!project || busy) return;
    const caption = project.timeline.captions.find((item) => item.id === id);
    if (!caption) return;
    selectedCaptionId = id;
    selectedClipId = '';
    selectedIds = [];
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      const delta =
        (event.key === 'ArrowRight' ? 1 : -1) * (event.shiftKey ? project.timeline.fps : 1);
      const start = Math.max(0, caption.start_frame + delta);
      caption.end_frame += start - caption.start_frame;
      caption.start_frame = start;
      caption.clip_id = null;
    } else if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      contextAction('delete');
    }
  }
  function contextAction(action: 'split' | 'delete' | 'ripple' | 'duplicate'): void {
    contextMenu = null;
    if (selectedCaption && project) {
      const caption = selectedCaption;
      if (action === 'delete')
        project.timeline.captions = project.timeline.captions.filter(
          (item) => item.id !== caption.id
        );
      else if (
        action === 'split' &&
        playhead > caption.start_frame &&
        playhead < caption.end_frame
      ) {
        project.timeline.captions.push({
          ...caption,
          id: crypto.randomUUID(),
          start_frame: Math.floor(playhead),
          clip_id: null,
        });
        caption.end_frame = Math.floor(playhead);
        caption.clip_id = null;
      } else if (action === 'duplicate')
        project.timeline.captions.push({
          ...caption,
          id: crypto.randomUUID(),
          start_frame: caption.end_frame,
          end_frame: caption.end_frame * 2 - caption.start_frame,
          clip_id: null,
        });
    } else if (action === 'split') splitSelected();
    else if (action === 'delete') deleteSelection();
    else if (action === 'ripple') deleteSelectedRipple();
    else duplicateSelected();
    void tick().then(() => {
      const target = selectedCaptionId
        ? `[data-caption-id="${CSS.escape(selectedCaptionId)}"]`
        : `[data-clip-id="${CSS.escape(selectedClipId)}"]`;
      document.querySelector<HTMLButtonElement>(target)?.focus();
    });
  }
  function startDrag(event: PointerEvent, track: Track, clip: Clip): void {
    if (event.button !== 0 || track.locked || busy) return;
    if (!selectedIds.includes(clip.id) || event.shiftKey) selectClip(track, clip, event.shiftKey);
    else {
      selectedTrackId = track.id;
      selectedClipId = clip.id;
    }
    if (!project) return;
    const tracks = project.timeline.tracks.filter((item) =>
      item.clips.some((part) => selectedIds.includes(part.id))
    );
    if (tracks.some((item) => item.locked || item.clips.some((part) => part.transition))) {
      error = 'ロック中またはトランジションのあるトラックでは移動できません';
      return;
    }
    const width =
      event.currentTarget instanceof HTMLElement
        ? (event.currentTarget.parentElement?.clientWidth ?? 0)
        : 0;
    if (!width) return;
    dragState = {
      x: event.clientX,
      width,
      total: totalFrames,
      starts: tracks.flatMap((item) =>
        item.clips
          .filter((part) => selectedIds.includes(part.id))
          .map((part) => ({ trackId: item.id, clipId: part.id, frame: part.start_frame }))
      ),
    };
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    dragging = true;
  }
  function moveDrag(event: PointerEvent): void {
    if (!dragState || !project) return;
    const state = dragState;
    let delta = Math.max(
      -Math.min(...state.starts.map((item) => item.frame)),
      Math.round(((event.clientX - state.x) / state.width) * state.total)
    );
    if (snapping) {
      const moving = state.starts.flatMap((item) => {
        const clip = project?.timeline.tracks
          .find((track) => track.id === item.trackId)
          ?.clips.find((part) => part.id === item.clipId);
        return clip ? [{ start: item.frame, end: item.frame + clip.duration_frames }] : [];
      });
      const targets = [
        0,
        Math.floor(playhead),
        ...project.timeline.markers.map((marker) => marker.frame),
        ...project.timeline.tracks.flatMap((track) =>
          track.clips
            .filter((clip) => !selectedIds.includes(clip.id))
            .flatMap((clip) => [clip.start_frame, clip.start_frame + clip.duration_frames])
        ),
      ];
      delta = snapMoveDelta(
        delta,
        moving,
        targets,
        Math.max(1, Math.round((8 / state.width) * state.total))
      );
    }
    for (const track of project.timeline.tracks) {
      if (!state.starts.some((item) => item.trackId === track.id)) continue;
      const clips = track.clips
        .map((clip) => ({
          ...clip,
          start_frame:
            state.starts.find((item) => item.clipId === clip.id)?.frame !== undefined
              ? (state.starts.find((item) => item.clipId === clip.id)?.frame ?? 0) + delta
              : clip.start_frame,
        }))
        .sort((a, b) => a.start_frame - b.start_frame);
      if (
        clips.some(
          (clip, index) =>
            index > 0 &&
            clips[index - 1].start_frame + clips[index - 1].duration_frames > clip.start_frame
        )
      )
        return;
    }
    for (const item of state.starts) {
      const clip = project.timeline.tracks
        .find((track) => track.id === item.trackId)
        ?.clips.find((part) => part.id === item.clipId);
      if (clip) clip.start_frame = item.frame + delta;
    }
  }
  function moveSelectedAcrossTracks(offset: number): boolean {
    if (!project || !selectedTrack || !selectedIds.length || !offset) return false;
    try {
      const targetIndex =
        project.timeline.tracks.findIndex((track) => track.id === selectedTrackId) + offset;
      const targetId = project.timeline.tracks[targetIndex]?.id;
      const tracks = moveClipsAcrossTracks(project.timeline.tracks, selectedIds, offset);
      if (!targetId) return false;
      project.timeline.tracks = tracks;
      selectedTrackId = targetId;
      error = '';
      return true;
    } catch (cause) {
      error = message(cause);
      return false;
    }
  }
  function moveSelectedByKeyboard(event: KeyboardEvent, track: Track, clip: Clip): void {
    if ((event.key === 'Delete' || event.key === 'Backspace') && !busy && !track.locked) {
      event.preventDefault();
      selectClip(track, clip);
      deleteSelection();
      return;
    }
    if (
      !project ||
      busy ||
      !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)
    )
      return;
    event.preventDefault();
    if (!selectedIds.includes(clip.id)) selectClip(track, clip);
    if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
      moveSelectedAcrossTracks(event.key === 'ArrowUp' ? -1 : 1);
      return;
    }
    const delta =
      (event.key === 'ArrowLeft' ? -1 : 1) * (event.shiftKey ? project.timeline.fps : 1);
    const tracks = project.timeline.tracks.filter((item) =>
      item.clips.some((part) => selectedIds.includes(part.id))
    );
    if (tracks.some((item) => item.locked || item.clips.some((part) => part.transition))) {
      error = 'ロック中またはトランジションのあるトラックでは移動できません';
      return;
    }
    for (const item of tracks) {
      const clips = item.clips
        .map((part) => ({
          ...part,
          start_frame: part.start_frame + (selectedIds.includes(part.id) ? delta : 0),
        }))
        .sort((a, b) => a.start_frame - b.start_frame);
      if (
        clips.some(
          (part, index) =>
            part.start_frame < 0 ||
            (index > 0 &&
              clips[index - 1].start_frame + clips[index - 1].duration_frames > part.start_frame)
        )
      ) {
        error = '移動先に重なるクリップがあります';
        return;
      }
    }
    for (const item of tracks)
      for (const part of item.clips) if (selectedIds.includes(part.id)) part.start_frame += delta;
    error = '';
  }
  function endDrag(event: PointerEvent): void {
    if (dragState && project) {
      const lane = document
        .elementFromPoint(event.clientX, event.clientY)
        ?.closest<HTMLElement>('[data-track-id]');
      const targetId = lane?.dataset.trackId;
      if (targetId && targetId !== selectedTrackId) {
        const from = project.timeline.tracks.findIndex((track) => track.id === selectedTrackId);
        const to = project.timeline.tracks.findIndex((track) => track.id === targetId);
        if (from >= 0 && to >= 0 && !moveSelectedAcrossTracks(to - from)) {
          for (const item of dragState.starts) {
            const clip = project.timeline.tracks
              .find((track) => track.id === item.trackId)
              ?.clips.find((part) => part.id === item.clipId);
            if (clip) clip.start_frame = item.frame;
          }
        }
      }
    }
    dragState = null;
    dragging = false;
  }
  async function importAsset(event: Event): Promise<void> {
    const input = event.currentTarget as HTMLInputElement;
    const file = input.files?.[0];
    if (!file || !project) return;
    busy = true;
    error = '';
    try {
      const asset = await addAsset(file);
      project.assets = [...project.assets.filter((item) => item.id !== asset.id), asset];
      previewAssetId = asset.id;
      notice = '素材を追加しました';
    } catch (cause) {
      error = message(cause);
    } finally {
      input.value = '';
      busy = false;
    }
  }
  async function uploadExisting(): Promise<void> {
    if (
      !project ||
      busy ||
      dirty ||
      !uploadSettings ||
      !project.output ||
      project.output.revision !== project.revision ||
      project.output.uploaded ||
      project.output.upload_status === 'unknown'
    )
      return;
    busy = true;
    activity = '動画をアップロードしています。完了までお待ちください。';
    error = '';
    notice = '';
    try {
      const result = await uploadProject(
        project.id,
        project.revision,
        uploadTitle,
        privacy,
        uploadTags
          .split(',')
          .map((tag) => tag.trim())
          .filter(Boolean)
      );
      project.output = result.output;
      notice = 'アップロードしました';
    } catch (cause) {
      error = message(cause);
      await refreshOutput(project.id);
    } finally {
      activity = '';
      busy = false;
    }
  }

  async function refreshOutput(id: string): Promise<void> {
    try {
      const current = await getProject(id);
      if (project?.id === id) project.output = current.output;
    } catch {
      /* 直前のエラーを画面に残す。 */
    }
  }

  async function confirmUploadResult(uploaded: boolean): Promise<void> {
    if (!project || busy) return;
    busy = true;
    error = '';
    try {
      const updated = await resolveProjectUpload(project.id, project.revision, uploaded);
      project.output = updated.output;
      notice = uploaded ? 'アップロード済みとして記録しました' : '未投稿として記録しました';
    } catch (cause) {
      error = message(cause);
    } finally {
      busy = false;
    }
  }

  async function runExport(uploadAfterExport: boolean): Promise<void> {
    if (!project || !hasClips || busy || project.output?.upload_status === 'unknown') return;
    if (dirty && !(await save())) return;
    if (!project || dirty) return;
    busy = true;
    activity = '動画を書き出しています。完了までお待ちください。';
    error = '';
    notice = '';
    try {
      const result = await exportProject(project.id, {
        revision: project.revision,
        filename,
        width: outputWidth,
        height: outputHeight,
        fps: outputFps,
        crf,
        subtitle_mode: subtitleMode,
      });
      project.output = result.output;
      if (uploadAfterExport && uploadSettings) {
        activity = '動画をアップロードしています。完了までお待ちください。';
        const uploaded = await uploadProject(
          project.id,
          project.revision,
          uploadTitle,
          privacy,
          uploadTags
            .split(',')
            .map((tag) => tag.trim())
            .filter(Boolean)
        );
        project.output = uploaded.output;
        notice = '書き出してアップロードしました';
      } else notice = '書き出しました。下のリンクから保存できます。';
    } catch (cause) {
      error = message(cause);
      await refreshOutput(project.id);
    } finally {
      activity = '';
      busy = false;
    }
  }
</script>

<svelte:window
  onpointerdown={(event) => {
    if (contextMenu && !contextElement?.contains(event.target as Node)) contextMenu = null;
  }}
/>

<BaseDialog
  bind:open
  title="動画編集"
  titleId="editor-title"
  maxWidth="100vw"
  maxHeight="100dvh"
  minHeight="100dvh"
  showFooter={false}
  showCloseButton={false}
  onClose={requestLeave}
>
  {#snippet header()}
    <div class="editor-header">
      <h2 id="editor-title">Splat Replay<span class="sr-only"> 動画編集</span></h2>
      {#if project}
        <button
          type="button"
          class="project-switch"
          disabled={busy}
          onclick={() => (confirmOpen = true)}>新しい編集</button
        >
        <div class="project-heading">
          <label class="title-label"
            ><span class="sr-only">編集タイトル</span><input
              bind:value={project.title}
              disabled={busy}
            /></label
          >
          <span class="save-state"
            >{busy
              ? '処理中…'
              : dirty
                ? '未保存の変更あり'
                : project.autosave
                  ? '自動保存済み'
                  : '保存済み'}</span
          >
        </div>
        <div class="header-actions">
          {#if dirty || !project.autosave}<button
              type="button"
              disabled={busy || !dirty}
              onclick={() => save()}>保存</button
            >{/if}
          <button
            type="button"
            class="export-trigger"
            disabled={busy || !hasClips || project.output?.upload_status === 'unknown'}
            onclick={() => runExport(false)}>書き出し</button
          ><button
            type="button"
            class="primary"
            aria-label="YouTube に投稿"
            disabled={busy}
            onclick={showOutput}
            ><span class="desktop-upload">YouTube に投稿</span><span
              class="mobile-upload"
              aria-hidden="true">投稿</span
            ><ChevronDown size={14} /></button
          >
        </div>
      {/if}
      <button class="header-close" type="button" aria-label="閉じる" onclick={requestLeave}
        ><X size={18} /></button
      >
    </div>
  {/snippet}
  {#if contextMenu}<div
      class="timeline-context"
      bind:this={contextElement}
      role="menu"
      tabindex="-1"
      style:left={`${contextMenu.x}px`}
      style:top={`${contextMenu.y}px`}
      onkeydown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          contextMenu = null;
        }
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault();
          const buttons = Array.from(
            contextElement!.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')
          );
          const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
          buttons[
            (index + (event.key === 'ArrowDown' ? 1 : buttons.length - 1)) % buttons.length
          ]?.focus();
        }
      }}
      onfocusout={(event) => {
        if (!contextElement?.contains(event.relatedTarget as Node)) contextMenu = null;
      }}
    >
      <button
        role="menuitem"
        disabled={(!selectedCaption && !!selectedTrack?.locked) ||
          !(selectedCaption
            ? playhead > selectedCaption.start_frame && playhead < selectedCaption.end_frame
            : selectedClip &&
              playhead > selectedClip.start_frame &&
              playhead < selectedClip.start_frame + selectedClip.duration_frames)}
        onclick={() => contextAction('split')}>再生位置で分割</button
      >
      <button role="menuitem" onclick={() => contextAction('duplicate')}>複製</button>
      <button role="menuitem" onclick={() => contextAction('delete')}>削除（隙間を残す）</button>
      {#if !selectedCaption}<button role="menuitem" onclick={() => contextAction('ripple')}
          >削除して隙間を詰める</button
        >{/if}
    </div>{/if}
  <div class="editor">
    {#if error && !outputOpen}<div class="status error" role="alert">{error}</div>{/if}
    {#if notice && !outputOpen}<div class="status passive-status" role="status">{notice}</div>{/if}
    {#if activity && !outputOpen}<div class="status" role="status">{activity}</div>{/if}
    {#if project?.output && !outputOpen}<div class="export-result">
        <a href={project.output.url} download>書き出した動画を保存</a
        >{#if project.output.subtitle_url}<a href={project.output.subtitle_url} download
            >字幕を保存</a
          >{/if}
      </div>{/if}
    {#if !project}
      {#if loading}<p role="status">編集内容を読み込んでいます…</p>{:else}<button
          type="button"
          onclick={() => openProject('workspace')}>編集内容を再読み込み</button
        >{/if}
    {:else}
      <div class="narrow-controls" aria-label="編集パネル">
        <button
          type="button"
          class="glass-pill"
          aria-pressed={narrowPanel === 'library'}
          onclick={() => (narrowPanel = narrowPanel === 'library' ? 'none' : 'library')}
          >動画・素材</button
        >
        <button
          type="button"
          class="glass-pill"
          aria-pressed={narrowPanel === 'inspector'}
          onclick={() => (narrowPanel = narrowPanel === 'inspector' ? 'none' : 'inspector')}
          >選択項目の設定</button
        >
      </div>
      <div class="workspace" inert={busy}>
        <aside class="panel library" class:narrow-open={narrowPanel === 'library'}>
          <div class="library-tabs" aria-label="素材パネル">
            <button
              type="button"
              class:active={libraryTab === 'battles'}
              aria-pressed={libraryTab === 'battles'}
              onclick={() => (libraryTab = 'battles')}>動画選択</button
            >
            <button
              type="button"
              class:active={libraryTab === 'assets'}
              aria-pressed={libraryTab === 'assets'}
              onclick={() => (libraryTab = 'assets')}>素材</button
            >
          </div>
          {#if libraryTab === 'battles'}
            {#if recordingsLoading}<p role="status">録画を読み込んでいます…</p>
            {:else if recordingError}<p role="alert">{recordingError}</p>
              <button type="button" onclick={loadRecordings}>録画を再読み込み</button>
            {:else if recordings.length}<div class="battles">
                <VideoSelection
                  videos={recordings}
                  selected={selectedBattleIds}
                  disabled={busy}
                  onSelect={applySelection}
                  onDelete={(video) => {
                    deleteTarget = video;
                    deleteOpen = true;
                  }}
                />
              </div>
            {:else}<p class="hint">録画はありません。</p>{/if}
          {:else}
            <div class="panel-head">
              <h3>素材</h3>
              <label class="import glass-pill"
                >追加<input
                  type="file"
                  accept="video/*,audio/*,image/*"
                  disabled={busy}
                  onchange={importAsset}
                /></label
              >
            </div>
            <p class="hint">素材を選ぶと内容を確認できます。</p>
            {#each assets as asset}<div class="asset" class:active={previewAssetId === asset.id}>
                <button class="asset-name" type="button" onclick={() => (previewAssetId = asset.id)}
                  ><strong>{asset.name}</strong><small
                    >{asset.kind === 'video'
                      ? '映像'
                      : asset.kind === 'audio'
                        ? '音声'
                        : '画像'}</small
                  ></button
                ><button
                  type="button"
                  class="glass-icon-button"
                  aria-label={`${asset.name}をタイムラインに追加`}
                  disabled={busy}
                  onclick={() => addToTimeline(asset)}>＋</button
                ><button
                  type="button"
                  class="glass-icon-button"
                  aria-label={`${asset.name}を再生位置に挿入`}
                  title="再生位置に挿入"
                  disabled={busy}
                  onclick={() => placeAsset(asset, 'insert')}>挿</button
                ><button
                  type="button"
                  class="glass-icon-button"
                  aria-label={`${asset.name}で再生位置を上書き`}
                  title="再生位置を上書き"
                  disabled={busy}
                  onclick={() => placeAsset(asset, 'overwrite')}>上</button
                >
              </div>{/each}
            <button
              type="button"
              class="glass-pill text-add"
              disabled={busy}
              onclick={() => addToTimeline(null)}>＋ テキスト</button
            >
          {/if}
        </aside>
        <section class="panel monitor">
          <CompositionPreview
            timeline={project.timeline}
            {assets}
            bind:frame={playhead}
            {soloTrackId}
          />
        </section>
        <aside class="panel inspector" class:narrow-open={narrowPanel === 'inspector'}>
          {#if selectedCaption}
            <h3>字幕を編集</h3>
            <label
              >字幕のテキスト<textarea rows="3" bind:value={selectedCaption.text}></textarea></label
            >
            <div class="caption-times">
              <label
                >開始<input
                  type="number"
                  min="0"
                  bind:value={selectedCaption.start_frame}
                  oninput={() => selectedCaption && (selectedCaption.clip_id = null)}
                /></label
              >
              <label
                >終了<input
                  type="number"
                  min="1"
                  bind:value={selectedCaption.end_frame}
                  oninput={() => selectedCaption && (selectedCaption.clip_id = null)}
                /></label
              >
            </div>
            <p class="hint">
              開始・終了はフレーム単位です。時刻を直接変更した字幕はクリップの移動に追従しません。
            </p>
            <button
              class="glass-pill"
              type="button"
              onclick={() => {
                if (project)
                  project.timeline.captions = project.timeline.captions.filter(
                    (caption) => caption.id !== selectedCaptionId
                  );
                selectedCaptionId = '';
              }}>字幕を削除</button
            >
          {:else if selectedClip && selectedTrack && !selectedTrack.locked}<ClipInspector
              clip={selectedClip}
              fps={project.timeline.fps}
              onDelete={deleteClip}
            />{:else}<h3>プロパティ</h3>
            <p class="hint">
              {selectedTrack?.locked
                ? 'トラックのロックを解除すると編集できます。'
                : '編集するクリップまたは字幕を選択してください。'}
            </p>{/if}
        </aside>
      </div>
      <section class="panel timeline" inert={busy}>
        <div class="timeline-head">
          <h3>タイムライン</h3>
          <div class="history-actions">
            <button
              class="glass-pill"
              type="button"
              disabled={busy || historyIndex <= 0}
              onclick={() => restoreHistory(-1)}
              aria-label="元に戻す"
              title="元に戻す"
            >
              <Undo2 size={17} /></button
            ><button
              class="glass-pill"
              type="button"
              disabled={busy || historyIndex >= historyCount - 1}
              onclick={() => restoreHistory(1)}
              aria-label="やり直す"
              title="やり直す"
            >
              <Redo2 size={17} /></button
            >
          </div>
          <div class="quick-actions">
            <button
              class="glass-pill"
              type="button"
              disabled={busy || selectedIds.length !== 1 || !selectedClip}
              onclick={splitSelected}
              aria-label="再生位置で分割">分割</button
            ><button
              class="glass-pill"
              type="button"
              disabled={busy || !selectedIds.length}
              onclick={deleteSelectedRipple}
              aria-label="選択をリップル削除"
              title="選択を削除して隙間を詰める">削除</button
            >
          </div>
          <details class="tool-menu" bind:this={addMenu}>
            <summary aria-label="タイムラインに追加"><Plus size={14} />追加</summary>
            <div class="tool-popover">
              <button
                class="glass-pill track-action"
                type="button"
                disabled={busy}
                onclick={() => {
                  if (!project) return;
                  const caption = {
                    id: crypto.randomUUID(),
                    start_frame: Math.floor(playhead),
                    end_frame: Math.floor(playhead) + project.timeline.fps * 3,
                    text: '',
                    clip_id: null,
                  };
                  project.timeline.captions.push(caption);
                  closeAddMenu();
                  selectedCaptionId = caption.id;
                  selectedClipId = '';
                  selectedIds = [];
                }}>＋ 字幕</button
              ><button
                class="glass-pill"
                type="button"
                disabled={busy}
                onclick={() => {
                  addTrack('video');
                  closeAddMenu();
                }}>＋ 映像トラック</button
              ><button
                class="glass-pill"
                type="button"
                disabled={busy}
                onclick={() => {
                  addTrack('audio');
                  closeAddMenu();
                }}>＋ 音声トラック</button
              >
            </div>
          </details>
          <details class="tool-menu">
            <summary>その他<ChevronDown size={13} /></summary>
            <div class="tool-popover">
              <button
                class="glass-pill"
                type="button"
                disabled={busy ||
                  selectedIds.length !== 1 ||
                  selectedClip?.kind !== 'video' ||
                  selectedTrack?.locked}
                onclick={detachAudio}>音声を分離</button
              ><button
                class="glass-pill"
                type="button"
                disabled={busy || !selectedIds.length}
                onclick={duplicateSelected}>選択を複製</button
              ><button
                class="glass-pill"
                type="button"
                disabled={busy || selectedIds.length < 2}
                onclick={() => groupSelected(true)}>グループ化</button
              ><button
                class="glass-pill"
                type="button"
                disabled={busy || !selectedIds.length}
                onclick={() => groupSelected(false)}>グループ解除</button
              >
              <details class="marker-details">
                <summary>マーカーを編集</summary>
                <div class="marker-header">
                  <h4>マーカー</h4>
                  <button
                    class="glass-pill"
                    type="button"
                    disabled={busy}
                    onclick={() =>
                      project?.timeline.markers.push({
                        id: crypto.randomUUID(),
                        frame: Math.floor(playhead),
                        name: `マーカー ${project.timeline.markers.length + 1}`,
                      })}>再生位置に追加</button
                  >
                </div>
                {#each project.timeline.markers as marker (marker.id)}<div class="marker-row">
                    <label>マーカー名<input maxlength="120" bind:value={marker.name} /></label
                    ><label
                      >位置（フレーム）<input
                        type="number"
                        min="0"
                        step="1"
                        bind:value={marker.frame}
                      /></label
                    ><button
                      class="glass-icon-button"
                      type="button"
                      aria-label={`${marker.name}を削除`}
                      onclick={() =>
                        project &&
                        (project.timeline.markers = project.timeline.markers.filter(
                          (item) => item.id !== marker.id
                        ))}>×</button
                    >
                  </div>{/each}
              </details>
            </div>
          </details>
          {#if compactTimeline}
            <details class="tool-menu mobile-view-menu">
              <summary>表示<ChevronDown size={13} /></summary>
              <div class="tool-popover">
                <label
                  >拡大率<select bind:value={timelineZoom}
                    ><option value={1}>1倍</option><option value={2}>2倍</option><option value={4}
                      >4倍</option
                    ><option value={8}>8倍</option></select
                  ></label
                ><label class="check"
                  ><input type="checkbox" bind:checked={snapping} /> スナップ</label
                >
              </div>
            </details>
          {:else}
            <div class="timeline-options">
              <label
                >拡大率<select bind:value={timelineZoom}
                  ><option value={1}>1倍</option><option value={2}>2倍</option><option value={4}
                    >4倍</option
                  ><option value={8}>8倍</option></select
                ></label
              ><label class="check"
                ><input type="checkbox" bind:checked={snapping} /> スナップ</label
              >
            </div>{/if}
        </div>
        <div class="timeline-scroll">
          <div class="timeline-canvas" style:width={`${timelineZoom * 100}%`}>
            <div
              class="playhead-line"
              role="presentation"
              onpointerdown={seekTimeline}
              onpointermove={moveSeek}
              style:left={`calc(${158 * (1 - playhead / totalFrames)}px + ${(playhead / totalFrames) * 100}%)`}
            ></div>
            <div
              class="ruler"
              role="slider"
              tabindex="0"
              aria-label="タイムラインの再生位置"
              aria-valuemin={0}
              aria-valuemax={totalFrames}
              aria-valuenow={Math.floor(playhead)}
              onpointerdown={seekTimeline}
              onpointermove={moveSeek}
              onkeydown={(event) => {
                if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
                  event.preventDefault();
                  playhead = Math.max(
                    0,
                    Math.min(
                      totalFrames,
                      playhead +
                        (event.key === 'ArrowRight' ? 1 : -1) *
                          (event.shiftKey ? project!.timeline.fps : 1)
                    )
                  );
                }
              }}
            >
              {#each Array.from({ length: 9 }, (_, index) => index) as index}<span
                  >{formatTime(Math.round((totalFrames * index) / 8), project.timeline.fps)}</span
                >{/each}
            </div>
            <div class="marker-ruler" aria-label="マーカーの位置">
              {#each project.timeline.markers as marker (marker.id)}<button
                  type="button"
                  class="marker-pin"
                  style:left={`${(marker.frame / totalFrames) * 100}%`}
                  aria-label={`${marker.name}へ移動`}
                  title={`${marker.name} ${formatTime(marker.frame, project.timeline.fps)}`}
                  onclick={() => (playhead = marker.frame)}>◆</button
                >{/each}
            </div>

            <div class="track caption-track">
              <div class="track-info">
                <strong>字幕</strong>
              </div>
              <div
                class="lane"
                role="group"
                onpointerdown={seekTimeline}
                onpointermove={moveSeek}
                aria-label="字幕のクリップ"
              >
                {#each project.timeline.captions as caption (caption.id)}<button
                    type="button"
                    class="clip caption-clip"
                    data-caption-id={caption.id}
                    class:selected={selectedCaptionId === caption.id}
                    style:left={`${(caption.start_frame / totalFrames) * 100}%`}
                    style:width={`${(Math.max(1, caption.end_frame - caption.start_frame) / totalFrames) * 100}%`}
                    aria-label={`字幕を編集：${caption.text || '空の字幕'}、開始 ${formatTime(caption.start_frame, project.timeline.fps)}`}
                    onpointerdown={(event) => beginTiming(event, caption.id, 'move')}
                    onpointermove={moveTiming}
                    onpointerup={() => finishTiming()}
                    onpointercancel={() => finishTiming(true)}
                    oncontextmenu={(event) => openClipMenu(event, undefined, undefined, caption.id)}
                    onkeydown={(event) => captionKey(event, caption.id)}
                    onclick={() => {
                      selectedCaptionId = caption.id;
                      selectedClipId = '';
                      selectedIds = [];
                    }}
                    ><span
                      class="trim-handle start"
                      role="separator"
                      aria-label="字幕の開始を調整"
                      onpointerdown={(event) => beginTiming(event, caption.id, 'start')}
                    ></span><span
                      class="trim-handle end"
                      role="separator"
                      aria-label="字幕の終了を調整"
                      onpointerdown={(event) => beginTiming(event, caption.id, 'end')}
                    ></span><span>{caption.text || '空の字幕'}</span></button
                  >{/each}
              </div>
            </div>
            {#each project.timeline.tracks as track}<div class="track">
                <div class="track-info" class:track-selected={selectedTrackId === track.id}>
                  <input aria-label="トラック名" bind:value={track.name} disabled={track.locked} />
                  <details>
                    <summary aria-label={`${track.name}のトラック操作`}>⋯</summary>
                    <div>
                      <button
                        class="glass-pill track-action"
                        type="button"
                        aria-label={`${track.name}を編集先に選択`}
                        onclick={() => {
                          selectedTrackId = track.id;
                          selectedClipId = '';
                          selectedIds = [];
                        }}>編集先</button
                      >
                      <button
                        class="glass-pill track-action"
                        type="button"
                        aria-label={`${track.name}を上へ`}
                        onclick={() => moveTrack(track, -1)}>↑</button
                      >
                      <button
                        class="glass-pill track-action"
                        type="button"
                        aria-label={`${track.name}を下へ`}
                        onclick={() => moveTrack(track, 1)}>↓</button
                      >
                      <button
                        class="glass-pill track-action"
                        type="button"
                        aria-label={`${track.name}をソロ`}
                        aria-pressed={soloTrackId === track.id}
                        title="プレビューの音声のみ切り替えます"
                        onclick={() => soloTrack(track)}
                        >{soloTrackId === track.id ? 'ソロ解除' : 'ソロ'}</button
                      >
                      <label><input type="checkbox" bind:checked={track.muted} /> 音消し</label
                      >{#if track.kind === 'video'}<label
                          ><input type="checkbox" bind:checked={track.hidden} /> 非表示</label
                        >{/if}<label
                        ><input type="checkbox" bind:checked={track.locked} /> ロック</label
                      >
                    </div>
                  </details>
                </div>
                <div
                  class="lane"
                  role="group"
                  onpointerdown={seekTimeline}
                  onpointermove={moveSeek}
                  aria-label={`${track.name}のクリップ`}
                  data-track-id={track.id}
                >
                  {#each track.clips as clip}<button
                      type="button"
                      class="clip"
                      data-clip-id={clip.id}
                      class:selected={selectedIds.includes(clip.id)}
                      class:audio={clip.kind === 'audio'}
                      class:overlay={clip.kind === 'text'}
                      class:retimed={clip.speed !== 1 || clip.speed_segments.length > 0}
                      style:left={`${(clip.start_frame / totalFrames) * 100}%`}
                      style:width={`${(clip.duration_frames / totalFrames) * 100}%`}
                      title={`${clip.name} ${formatTime(clip.start_frame, project.timeline.fps)}`}
                      onpointerdown={(event) => startDrag(event, track, clip)}
                      onpointermove={(event) => (timingDrag ? moveTiming(event) : moveDrag(event))}
                      onpointerup={(event) => (timingDrag ? finishTiming() : endDrag(event))}
                      oncontextmenu={(event) => openClipMenu(event, track, clip)}
                      onpointercancel={() => {
                        if (timingDrag) finishTiming(true);
                        dragState = null;
                        dragging = false;
                      }}
                      onkeydown={(event) => moveSelectedByKeyboard(event, track, clip)}
                      aria-label={`${clip.name}、開始 ${formatTime(clip.start_frame, project.timeline.fps)}、長さ ${formatTime(clip.duration_frames, project.timeline.fps)}。矢印キーで移動`}
                      onclick={(event) => {
                        if (event.detail === 0) selectClip(track, clip, event.shiftKey);
                      }}
                      ><span
                        class="trim-handle start"
                        role="separator"
                        aria-label="クリップの開始を調整"
                        onpointerdown={(event) => beginTiming(event, clip.id, 'start', clip, track)}
                      ></span><span
                        class="trim-handle end"
                        role="separator"
                        aria-label="クリップの終了を調整"
                        onpointerdown={(event) => beginTiming(event, clip.id, 'end', clip, track)}

                      ></span>{#if clip.asset_id && (clip.kind === 'audio' || clip.kind === 'video')}<ClipWaveform
                          projectId={project.id}
                          {clip}
                          sourceDuration={assets.find((asset) => asset.id === clip.asset_id)
                            ?.duration_seconds ?? 0}
                          fps={project.timeline.fps}
                        />{/if}<span>{clip.name}</span><small
                        >{formatTime(clip.duration_frames, project.timeline.fps)}</small
                      ></button
                    >{/each}
                </div>
              </div>{/each}
          </div>
        </div>
      </section>
      <div class="editor-footer">
        <span class="footer-state">編集中も自動録画は続きます</span>
      </div>
      <BaseDialog
        bind:open={outputOpen}
        title="YouTube に投稿"
        titleId="editor-output-title"
        maxWidth="56rem"
        maxHeight="90vh"
        minHeight="auto"
        showFooter={false}
        showCloseButton
        allowBackdropClose
        onClose={closeOutput}
      >
        <section class="panel output">
          {#if error}<div class="status error" role="alert">{error}</div>{/if}
          {#if notice}<div class="status" role="status">{notice}</div>{/if}
          {#if activity}<div class="status" role="status">{activity}</div>{/if}
          {#if uploadSettings}<div class="output-fields">
              <label>YouTube のタイトル<input bind:value={uploadTitle} maxlength="100" /></label
              ><label
                >タグ<input bind:value={uploadTags} placeholder="スプラトゥーン3, バトル" /><small
                  >カンマで区切って入力</small
                ></label
              ><label
                >公開設定<select
                  value={privacy}
                  onchange={(event) =>
                    (privacy = event.currentTarget.value as UploadSettings['privacy_status'])}
                  ><option value="private">非公開</option><option value="unlisted">限定公開</option
                  ><option value="public">公開</option></select
                ></label
              >
            </div>{:else}<p class="hint">
              アップロード設定を取得できませんでした。書き出しは利用できます。
            </p>{/if}
          <div class="actions">
            {#if uploadSettings}<button
                class="glass-pill"
                type="button"
                disabled={busy ||
                  !uploadTitle.trim() ||
                  !project.output ||
                  project.output.revision !== project.revision ||
                  project.output.uploaded ||
                  project.output.upload_status === 'unknown' ||
                  dirty}
                onclick={uploadExisting}>書き出し済みの動画をアップロード</button
              ><button
                class="glass-pill"
                type="button"
                disabled={busy ||
                  !filename ||
                  !hasClips ||
                  !uploadTitle.trim() ||
                  project.output?.upload_status === 'unknown'}
                onclick={() => runExport(true)}
                >{dirty && !project.autosave
                  ? '保存して書き出し・アップロード'
                  : '書き出してアップロード'}</button
              >{/if}{#if project.output}<a class="glass-pill" href={project.output.url} download
                >動画をダウンロード</a
              >{#if project.output.subtitle_url}<a
                  class="glass-pill"
                  href={project.output.subtitle_url}
                  download>字幕をダウンロード</a
                >{/if}<span class="hint"
                >{project.output.revision === project.revision && !dirty
                  ? '現在の版'
                  : '以前の版'}{project.output.uploaded ? '・アップロード済み' : ''}</span
              >{/if}
          </div>
          {#if project.output?.upload_status === 'unknown'}
            <p>
              アップロード結果を確認できませんでした。YouTube Studio
              で動画の有無を確認してください。
            </p>
            <div class="actions">
              <button
                class="glass-pill"
                type="button"
                disabled={busy}
                onclick={() => confirmUploadResult(true)}>投稿済みを確認した</button
              >
              <button
                class="glass-pill"
                type="button"
                disabled={busy}
                onclick={() => confirmUploadResult(false)}>未投稿を確認した</button
              >
            </div>
          {/if}
        </section>
      </BaseDialog>
    {/if}
  </div>
</BaseDialog>
<BaseDialog
  bind:open={leaveOpen}
  title="保存していない変更"
  titleId="editor-leave-title"
  maxWidth="32rem"
  minHeight="auto"
  showFooter={false}
>
  <div class="leave-confirm">
    <p>変更を保存してから閉じますか？</p>
    {#if error}<p class="status error" role="alert">{error}</p>{/if}
    <div class="leave-actions">
      <button class="glass-pill primary" type="button" disabled={busy} onclick={saveAndLeave}
        >保存して閉じる</button
      >
      <button class="glass-pill" type="button" disabled={busy} onclick={discardAndLeave}
        >変更を破棄</button
      >
      <button class="glass-pill" type="button" disabled={busy} onclick={() => (leaveOpen = false)}
        >編集に戻る</button
      >
    </div>
  </div>
</BaseDialog>
<ConfirmDialog
  bind:isOpen={deleteOpen}
  message={`「${deleteTarget?.name ?? ''}」の元録画と録画に付随するデータを削除します。この録画を使うクリップと紐づく字幕も削除されます。書き出した動画は残ります。この操作は取り消せません。`}
  confirmText="元録画を削除"
  onConfirm={removeRecording}
  onCancel={() => (deleteOpen = false)}
/>
<ConfirmDialog
  bind:isOpen={confirmOpen}
  message="動画の選択とタイムラインを空にして、新しい編集を始めますか？ 現在の編集内容は元に戻せません。元録画は残ります。"
  confirmText="新しい編集を始める"
  onConfirm={resetEditing}
  onCancel={() => (confirmOpen = false)}
/>

<style>
  .project-switch {
    padding: 6px 8px;
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.85);
    background: transparent;
    border: 1px solid var(--glass-border);
    border-radius: 6px;
  }
  .clip .trim-handle {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 9px;
    z-index: 4;
    cursor: ew-resize;
    background: rgba(var(--theme-rgb-white), 0.2);
    touch-action: none;
  }
  .trim-handle.start {
    left: 0;
  }
  .trim-handle.end {
    right: 0;
  }
  .clip {
    touch-action: none;
  }
  .ruler {
    cursor: crosshair;
    touch-action: none;
  }
  .timeline-context {
    position: fixed;
    z-index: 100;
    width: 220px;
    padding: 6px;
    border: 1px solid var(--glass-border);
    border-radius: 10px;
    background: rgb(var(--theme-rgb-surface-card));
    box-shadow: 0 12px 36px rgba(var(--theme-rgb-black), 0.5);
  }
  .timeline-context button {
    display: block;
    width: 100%;
    padding: 10px;
    text-align: left;
    background: transparent;
    color: var(--theme-color-white);
    border: 0;
  }
  .timeline-context button:hover,
  .timeline-context button:focus-visible {
    background: rgba(var(--theme-rgb-accent), 0.15);
  }
  .export-result {
    flex-wrap: wrap;
    align-items: center;
    display: flex;
    gap: 16px;
    padding: 4px 16px;
    font-size: 12px;
  }

  /* 編集画面は外枠が高さを所有し、各作業領域の内容だけをスクロールする。 */
  :global(.dialog-overlay:has(> .dialog-container > .dialog-header > .editor-header)) {
    padding: 0;
    background: rgba(var(--theme-rgb-black), 0.9);
  }
  :global(.dialog-container:has(> .dialog-header > .editor-header)) {
    width: 100vw;
    height: 100dvh;
    border: 0;
    border-radius: 0;
    box-shadow: none;
    background:
      radial-gradient(ellipse at 30% -50%, rgba(var(--theme-rgb-accent), 0.12), transparent 70%),
      rgba(var(--theme-rgb-black), 0.98);
    text-align: left;
  }
  :global(.dialog-header:has(> .editor-header)) {
    height: 82px;
    padding: 0 20px;
    background: none;
    margin: 0 20px;
    padding-left: 0;
    padding-right: 0;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.08);
  }
  :global(.dialog-body:has(> .editor)) {
    padding: 16px 20px 0;
    display: flex;
    min-height: 0;
    overflow: hidden;
  }
  .editor,
  .editor-header {
    color: var(--theme-color-white);
    font-size: 14px;
    text-align: left;
  }
  .editor :global(*),
  .editor-header :global(*) {
    box-sizing: border-box;
  }
  .editor {
    display: flex;
    flex-direction: column;
    gap: 16px;
    flex: 1;
    min-width: 0;
    min-height: 0;
    position: relative;
    overflow: visible;
  }
  .editor-header {
    display: flex;
    align-items: center;
    gap: 20px;
    min-width: 0;
    width: 100%;
  }
  .editor-header h2 {
    font-size: 21px;
    font-weight: 700;
    white-space: nowrap;
    letter-spacing: -0.5px;
    text-shadow: none;
    color: var(--theme-accent-color);
  }
  .project-heading {
    border-left: 1px solid rgba(var(--theme-rgb-white), 0.15);
    padding-left: 20px;
    min-width: 0;
    flex: 1;
  }
  .title-label input {
    font-size: 16px;
    font-weight: 600;
    background: transparent;
    border: 1px solid transparent;
    padding: 2px 0;
    width: min(100%, 440px);
    text-overflow: ellipsis;
  }
  .title-label input:hover,
  .title-label input:focus {
    border-color: rgba(var(--theme-rgb-white), 0.18);
  }
  .save-state {
    display: block;
    color: rgba(var(--theme-rgb-light-slate), 0.7);
    font-size: 11px;
    margin-top: 2px;
  }
  .header-actions {
    display: flex;
    gap: 10px;
    align-items: center;
    margin-left: auto;
    flex-shrink: 0;
  }
  .editor button,
  .editor-header button {
    font: inherit;
    color: inherit;
    border: 1px solid rgba(var(--theme-rgb-white), 0.14);
    background: linear-gradient(
      145deg,
      rgba(var(--theme-rgb-white), 0.055),
      rgba(var(--theme-rgb-white), 0.015)
    );
    padding: 8px 12px;
    border-radius: 8px;
    box-shadow: none;
    cursor: pointer;
    line-height: 1.4;
    transform: none;
    letter-spacing: normal;
  }
  .editor button:hover,
  .editor-header button:hover {
    border-color: rgba(var(--theme-rgb-accent), 0.5);
    background-color: rgba(var(--theme-rgb-accent), 0.06);
  }
  .editor button:disabled,
  .editor-header button:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
  .editor-header .header-close {
    margin-left: auto;
    padding: 8px;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .editor-header .header-close {
    border-color: transparent;
    background: none;
    color: rgba(var(--theme-rgb-light-slate), 0.65);
  }
  .editor-header .primary {
    background: linear-gradient(
      120deg,
      rgba(var(--theme-rgb-accent), 1),
      rgba(var(--theme-rgb-accent-strong), 1)
    );
    color: var(--theme-color-black);
    border-color: rgba(var(--theme-rgb-accent), 0.8);
    font-weight: 650;
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 10px 16px;
  }
  .mobile-upload {
    display: none;
  }
  h3,
  p,
  h4 {
    margin: 0;
  }
  h3 {
    font-size: 14px;
    font-weight: 600;
    text-align: left;
  }
  p,
  .hint {
    font-size: 11px;
    line-height: 1.7;
    color: rgba(var(--theme-rgb-light-slate), 0.68);
  }
  .workspace {
    display: grid;
    grid-template-columns: 292px minmax(0, 1fr) 254px;
    grid-template-rows: minmax(0, 1fr);
    gap: 16px;
    flex: 1 1 0;
    min-height: 240px;
    min-width: 0;
  }
  .panel {
    background: linear-gradient(
      145deg,
      rgba(var(--theme-rgb-surface-card-deep), 0.86),
      rgba(var(--theme-rgb-surface-card-deep), 0.68)
    );
    border: 1px solid rgba(var(--theme-rgb-white), 0.09);
    border-radius: 12px;
    min-width: 0;
    min-height: 0;
  }
  .library {
    overflow: auto;
    padding: 0 9px 12px;
    scrollbar-width: thin;
  }
  .library-tabs {
    height: 49px;
    display: flex;
    align-items: center;
    gap: 28px;
    padding: 0 7px;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.08);
    margin-bottom: 12px;
    position: sticky;
    top: 0;
    background: rgba(var(--theme-rgb-surface-card-deep), 0.96);
    z-index: 3;
  }
  .library-tabs button {
    height: 49px;
    border: 0;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 0;
    background: none;
    font-size: 13px;
    color: rgba(var(--theme-rgb-light-slate), 0.75);
  }
  .library-tabs button.active {
    border-bottom-color: var(--theme-accent-color);
    color: var(--theme-accent-color);
    font-weight: 600;
  }
  .battles {
    display: grid;
    gap: 10px;
  }
  .monitor {
    border: 0;
    background: none;
    border-radius: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    gap: 0;
  }
  .inspector {
    overflow: auto;
    padding: 0 16px 16px;
    display: flex;
    flex-direction: column;
    gap: 16px;
    scrollbar-width: thin;
  }
  .inspector > h3 {
    margin: 0 -16px;
    padding: 16px;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.08);
    flex: none;
  }
  .inspector > label {
    margin-top: 0;
  }
  .inspector textarea {
    min-height: 90px;
    resize: vertical;
    font-size: 14px;
    line-height: 1.8;
    padding: 12px;
  }
  .caption-times {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 9px;
  }
  .inspector > button {
    align-self: flex-start;
    font-size: 11px;
  }
  .inspector > .hint {
    font-size: 11px;
  }
  label {
    display: grid;
    gap: 8px;
    font-size: 12px;
    color: rgba(var(--theme-rgb-light-slate), 0.78);
  }
  input,
  textarea,
  select {
    box-sizing: border-box;
    min-width: 0;
    width: 100%;
    padding: 10px 8px;
    border-radius: 8px;
    border: 1px solid rgba(var(--theme-rgb-white), 0.14);
    background: rgba(var(--theme-rgb-black), 0.28);
    color: var(--theme-color-white);
    font: inherit;
  }
  input[type='checkbox'] {
    width: 16px;
    height: 16px;
    margin: 0;
    accent-color: var(--theme-accent-color);
    flex-shrink: 0;
  }
  .timeline {
    height: 320px;
    flex: 0 0 320px;
    display: flex;
    flex-direction: column;
    overflow: visible;
    position: relative;
  }
  .timeline-head {
    height: 52px;
    flex: none;
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 0 16px;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.08);
    position: relative;
    z-index: 5;
  }
  .timeline-head h3 {
    white-space: nowrap;
  }
  .history-actions {
    display: flex;
    gap: 4px;
    padding-left: 12px;
    border-left: 1px solid rgba(var(--theme-rgb-white), 0.12);
  }
  .timeline-head button {
    font-size: 12px;
    padding: 6px 8px;
    background: none;
    border-color: transparent;
    white-space: nowrap;
  }
  .history-actions button {
    display: flex;
    padding: 6px;
  }
  .quick-actions {
    display: flex;
    gap: 8px;
  }
  .tool-menu {
    position: relative;
    font-size: 12px;
    flex: none;
  }
  .tool-menu > summary {
    list-style: none;
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 8px;
    border: 1px solid rgba(var(--theme-rgb-white), 0.12);
    border-radius: 7px;
    cursor: pointer;
  }
  .tool-menu > summary::-webkit-details-marker {
    display: none;
  }
  .tool-popover {
    position: absolute;
    top: calc(100% + 8px);
    left: 0;
    display: grid;
    gap: 4px;
    min-width: 200px;
    max-width: 360px;
    padding: 8px;
    border: 1px solid rgba(var(--theme-rgb-white), 0.18);
    border-radius: 8px;
    background: rgba(var(--theme-rgb-surface-card-deep), 0.98);
    box-shadow: 0 8px 20px rgba(var(--theme-rgb-black), 0.35);
    z-index: 10;
  }
  .tool-popover > button {
    text-align: left;
  }
  .tool-popover .marker-details {
    padding: 6px 8px;
  }
  .marker-details summary {
    cursor: pointer;
  }
  .marker-header {
    display: flex;
    gap: 8px;
    align-items: center;
    margin-top: 8px;
  }
  .marker-header h4 {
    display: none;
  }
  .marker-row {
    display: flex;
    gap: 8px;
    margin-top: 8px;
    align-items: end;
  }
  .marker-row label {
    max-width: 120px;
    font-size: 11px;
  }
  .marker-row input {
    padding: 6px;
  }
  .timeline-options {
    margin-left: auto;
    display: flex;
    gap: 16px;
    align-items: center;
  }
  .timeline-options label {
    display: flex;
    align-items: center;
    gap: 8px;
    white-space: nowrap;
    font-size: 11px;
  }
  .timeline-options select {
    padding: 5px 6px;
    width: 64px;
  }
  .timeline-options .check {
    color: var(--theme-accent-color);
  }
  .timeline-scroll {
    flex: 1;
    min-height: 0;
    overflow: auto;
    border-radius: 0 0 12px 12px;
    scrollbar-width: thin;
  }
  .timeline-canvas {
    min-width: 100%;
    position: relative;
  }
  .ruler {
    position: sticky;
    top: 0;
    z-index: 3;
    margin-left: 158px;
    height: 31px;
    padding: 0 8px 0 0;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 10px;
    color: rgba(var(--theme-rgb-light-slate), 0.67);
    background: rgba(var(--theme-rgb-surface-card-deep), 0.96);
    font-variant-numeric: tabular-nums;
  }
  .playhead-line {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 9px;
    margin-left: -4px;
    background: linear-gradient(
      to right,
      transparent 4px,
      var(--theme-accent-color) 4px,
      var(--theme-accent-color) 5px,
      transparent 5px
    );
    z-index: 4;
    pointer-events: auto;
    cursor: ew-resize;
    touch-action: none;
  }
  .playhead-line:before {
    content: '';
    position: absolute;
    left: 0;
    top: 0;
    border-top: 9px solid var(--theme-accent-color);
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
  }
  .marker-ruler {
    position: relative;
    height: 0;
    margin-left: 158px;
  }
  .editor .marker-pin {
    position: absolute;
    z-index: 4;
    top: -16px;
    transform: translateX(-50%);
    border: 0;
    background: none;
    padding: 0;
    color: var(--theme-status-warning);
    font-size: 12px;
  }
  .track {
    display: grid;
    grid-template-columns: 158px minmax(0, 1fr);
    height: 44px;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.06);
  }
  .track-info {
    position: sticky;
    left: 0;
    z-index: 2;
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 0 12px 0 16px;
    background: rgba(var(--theme-rgb-surface-card-deep), 0.97);
    min-width: 0;
    font-size: 12px;
  }
  .track-info strong {
    font-weight: 400;
  }
  .track-info > input {
    border: 1px solid transparent;
    background: none;
    padding: 2px 0;
    font-size: 12px;
    text-overflow: ellipsis;
  }
  .track-info > input:focus {
    border-color: rgba(var(--theme-rgb-accent), 0.5);
  }
  .track-selected {
    box-shadow: inset 2px 0 var(--theme-accent-color);
  }
  .track-info details {
    flex: none;
    font-size: 12px;
  }
  .track-info summary {
    list-style: none;
    cursor: pointer;
    color: rgba(var(--theme-rgb-light-slate), 0.65);
    padding: 4px;
  }
  .track-info details > div {
    position: absolute;
    left: 12px;
    top: 40px;
    padding: 12px;
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    width: 260px;
    border: 1px solid rgba(var(--theme-rgb-white), 0.18);
    border-radius: 8px;
    background: rgba(var(--theme-rgb-surface-card-deep), 0.98);
    z-index: 8;
  }
  .track-info:has(details[open]) {
    z-index: 8;
  }
  .track-info label {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
  }
  .track-info .track-action {
    font-size: 11px;
    padding: 4px 6px;
  }
  .lane {
    position: relative;
    min-width: 0;
    background: repeating-linear-gradient(
      90deg,
      transparent 0,
      transparent calc(12.5% - 1px),
      rgba(var(--theme-rgb-white), 0.035) 12.5%
    );
  }
  .editor .clip {
    touch-action: none;
    position: absolute;
    top: 5px;
    bottom: 5px;
    min-width: 8px;
    border: 1px solid rgba(var(--theme-rgb-info), 0.4);
    border-radius: 5px;
    background: rgba(var(--theme-rgb-info), 0.22);
    overflow: hidden;
    display: flex;
    align-items: center;
    padding: 0 10px;
    text-align: left;
    color: var(--theme-color-white);
  }
  .editor .clip.audio {
    background: rgba(var(--theme-rgb-success), 0.2);
    border-color: rgba(var(--theme-rgb-success), 0.4);
  }
  .editor .clip.caption-clip {
    background: rgba(var(--theme-rgb-purple-preview), 0.25);
    border-color: rgba(var(--theme-rgb-purple-preview), 0.5);
  }
  .editor .clip.selected {
    border: 2px solid var(--theme-accent-color);
    background: rgba(var(--theme-rgb-accent), 0.13);
  }
  .clip span {
    font-size: 11px;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    z-index: 1;
  }
  .clip small {
    display: none;
  }
  .editor-footer {
    height: 28px;
    flex: none;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.62);
    margin-top: -8px;
  }
  .footer-state:before {
    content: '';
    display: inline-block;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--theme-status-success);
    margin-right: 6px;
  }
  .editor > .status {
    position: absolute;
    top: 4px;
    left: 50%;
    transform: translateX(-50%);
    max-width: 80%;
    padding: 8px 16px;
    border-radius: 8px;
    z-index: 20;
    background: rgba(var(--theme-rgb-surface-card-deep), 0.97);
    border: 1px solid rgba(var(--theme-rgb-success), 0.3);
    font-size: 12px;
    color: var(--theme-status-success);
  }
  .status.error {
    color: var(--theme-status-danger);
    border-color: rgba(var(--theme-rgb-danger), 0.4);
    white-space: pre-wrap;
  }
  .narrow-controls {
    display: none;
  }
  small {
    font-size: 11px;
    color: rgba(var(--theme-rgb-light-slate), 0.7);
  }
  .panel-head,
  .actions,
  .leave-actions {
    display: flex;
    gap: 8px;
    align-items: center;
    flex-wrap: wrap;
  }
  .panel-head {
    justify-content: space-between;
    margin: 16px 7px;
  }
  .asset {
    display: flex;
    gap: 4px;
    align-items: center;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.08);
    padding: 8px 0;
  }
  .editor .asset-name {
    flex: 1;
    min-width: 0;
    display: grid;
    text-align: left;
    background: none;
    border: 0;
    padding: 8px;
  }
  .asset-name strong {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 12px;
  }
  .asset-name small {
    font-size: 10px;
  }
  .import {
    position: relative;
    cursor: pointer;
  }
  .import input {
    position: absolute;
    width: 1px;
    height: 1px;
    opacity: 0;
  }
  .text-add {
    margin-top: 12px;
  }
  .output {
    display: grid;
    gap: 16px;
    padding: 16px;
    align-content: start;
    overflow: auto;
  }
  .output-fields {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }
  .output-fields label {
    flex: 1;
    min-width: 100px;
  }
  .leave-confirm {
    display: grid;
    gap: 16px;
  }
  .status {
    padding: 8px;
    font-size: 12px;
  }
  .primary,
  a {
    color: var(--theme-accent-color);
  }
  a {
    text-decoration: none;
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
  }
  button:focus-visible,
  input:focus-visible,
  select:focus-visible,
  textarea:focus-visible,
  summary:focus-visible,
  a:focus-visible {
    outline: 2px solid var(--theme-accent-color);
    outline-offset: 2px;
  }
  @media (max-width: 1200px) {
    .workspace {
      grid-template-columns: 252px minmax(0, 1fr) 230px;
      gap: 12px;
    }
    .timeline-head {
      gap: 8px;
    }
    .timeline-options {
      gap: 8px;
    }
    .editor-header {
      gap: 12px;
    }
    .project-heading {
      padding-left: 12px;
    }
  }
  @media (max-width: 900px) {
    .editor-header .project-switch {
      grid-column: 2;
      grid-row: 1;
      padding: 8px 6px;
      font-size: 11px;
    }
    :global(.dialog-header:has(> .editor-header)) {
      height: 96px;
      margin: 0 12px;
    }
    .editor-header {
      display: grid;
      grid-template-columns: auto 48px minmax(0, 1fr) 28px;
      gap: 8px;
    }
    .editor-header h2 {
      font-size: 16px;
    }
    .project-heading {
      grid-column: 3;
      min-width: 0;
      padding-left: 8px;
    }
    .title-label input {
      font-size: 13px;
    }
    .save-state {
      font-size: 10px;
    }
    .header-actions {
      grid-row: 2;
      grid-column: 1 / -1;
      justify-content: flex-end;
      margin: 0;
      gap: 8px;
    }
    .header-close {
      grid-row: 1;
      grid-column: 4;
    }
    .editor-header button {
      font-size: 12px;
      padding: 6px 10px;
    }
    .editor-header .primary {
      padding: 7px 12px;
      gap: 8px;
    }
    .editor-header .header-close {
      padding: 6px;
    }
    .desktop-upload {
      display: none;
    }
    .mobile-upload {
      display: inline;
    }
    :global(.dialog-body:has(> .editor)) {
      padding: 8px 12px 0;
    }
    .editor {
      gap: 8px;
      overflow: auto;
    }
    .narrow-controls {
      display: flex;
      gap: 8px;
      flex: none;
    }
    .narrow-controls button {
      font-size: 11px;
      padding: 6px 10px;
    }
    .workspace {
      flex: none;
      height: clamp(220px, 38vh, 380px);
      min-height: 220px;
      grid-template-columns: minmax(0, 1fr);
      position: relative;
    }
    .monitor {
      grid-row: 1;
      grid-column: 1;
    }
    .library,
    .inspector {
      display: none;
    }
    .library.narrow-open,
    .inspector.narrow-open {
      display: flex;
      flex-direction: column;
      position: absolute;
      inset: 0;
      z-index: 9;
      background: rgba(var(--theme-rgb-surface-card-deep), 0.98);
    }
    .library.narrow-open {
      display: block;
    }
    .timeline {
      height: 300px;
      flex: 0 0 300px;
      min-height: 300px;
    }
    .timeline-head {
      gap: 6px;
      padding: 0 8px;
      height: 48px;
      overflow: visible;
    }
    .timeline-head h3 {
      font-size: 11px;
    }
    .history-actions {
      padding-left: 0;
      border: 0;
      gap: 0;
    }
    .timeline-head button,
    .tool-menu {
      font-size: 10px;
    }
    .quick-actions {
      gap: 0;
    }
    .timeline-options {
      display: none;
    }
    .tool-menu > summary {
      padding: 5px;
    }
    .timeline-head .tool-popover {
      left: auto;
      right: 0;
    }
    .timeline-canvas {
      min-width: 700px;
    }
    .editor-footer {
      font-size: 10px;
      gap: 8px;
      min-height: 28px;
      margin: 0;
    }
    .footer-state {
      max-width: 65%;
    }
    .editor > .status {
      max-width: 90%;
      font-size: 11px;
    }
    .editor-header h2 .sr-only {
      display: none;
    }
  }
  @media (max-height: 760px) and (min-width: 901px) {
    .timeline {
      height: 280px;
      flex-basis: 280px;
    }
    .workspace {
      min-height: 200px;
    }
    .editor {
      overflow: auto;
    }
  }
  .editor .clip.overlay {
    background: rgba(var(--theme-rgb-purple-preview), 0.25);
    border-color: rgba(var(--theme-rgb-purple-preview), 0.5);
  }
  .editor .clip.retimed {
    background: rgba(var(--theme-rgb-warning), 0.18);
    border-color: rgba(var(--theme-rgb-warning), 0.45);
  }
  .editor .clip.selected {
    border-color: var(--theme-accent-color);
  }
  .passive-status {
    pointer-events: none;
  }
  .mobile-view-menu {
    display: none;
  }
  .save-state:before {
    content: '✓ ';
  }
  @media (max-width: 900px) {
    .mobile-view-menu {
      display: block;
    }
    .quick-actions {
      gap: 0;
    }
    .mobile-view-menu .check {
      display: flex;
      gap: 8px;
      align-items: center;
    }
    .timeline-head {
      gap: 8px;
    }
    .tool-popover {
      max-height: 220px;
      overflow: auto;
    }
  }
  @media (max-width: 900px) {
    .timeline-head {
      gap: 4px;
    }
    .timeline-head h3 {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
    }
    .quick-actions {
      display: flex;
    }
    .timeline-options {
      display: none;
    }
  }
</style>
