import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import EditingProjects from './EditingProjects.svelte';
import * as api from '../../api/editingProjects';
import type { Project } from '../../api/editingProjects';
import { newClip, newTrack } from '../../editor/timeline';

vi.mock('../../api/editingProjects', () => ({
  listRecordingGroups: vi.fn(),
  getProject: vi.fn(),
  previewSelection: vi.fn(),
  resetWorkspace: vi.fn(),
  deleteRecording: vi.fn(),
  getUploadSettings: vi.fn(),
  saveProject: vi.fn(),
  addAsset: vi.fn(),
  exportProject: vi.fn(),
  uploadProject: vi.fn(),
}));
const fixture = (): Project => ({
  id: 'workspace',
  title: 'テスト動画',
  revision: 1,
  completed: false,
  autosave: false,
  battles: [],
  timeline_edited: false,
  keep_recordings: true,
  assets: [],
  output: null,
  timeline: { fps: 60, width: 1920, height: 1080, tracks: [], captions: [], markers: [] },
});
beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({ ok: true, json: async () => ({ peaks: [] }) })
  );
  vi.mocked(api.listRecordingGroups).mockResolvedValue({ groups: [] });
  vi.mocked(api.previewSelection).mockImplementation(async (project, ids) => ({
    ...project,
    battles: ids.map((id, index) => ({
      id,
      number: index + 1,
      selected: true,
      result_url: null,
      kill: null,
      death: null,
      special: null,
    })),
  }));
  vi.mocked(api.getProject).mockImplementation(async () => fixture());
  vi.mocked(api.getUploadSettings).mockResolvedValue({ privacy_status: 'private' });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
async function openEditor() {
  const user = userEvent.setup();
  render(EditingProjects, { props: { open: true } });
  await screen.findByLabelText('編集タイトル');
  if (
    screen.getByRole('button', { name: '素材', exact: true }).getAttribute('aria-pressed') !==
    'true'
  )
    await user.click(screen.getByRole('button', { name: '素材', exact: true }));
  return user;
}
describe('手動編集', () => {
  it('字幕の選択と素材タブの切り替えで編集対象を保持する', async () => {
    const user = await openEditor();
    await user.click(screen.getByLabelText('タイムラインに追加'));
    await user.click(screen.getByRole('button', { name: '＋ 字幕' }));
    await user.type(screen.getByLabelText('字幕のテキスト'), '見どころ');
    await user.click(screen.getByRole('button', { name: '動画選択' }));
    await user.click(screen.getByRole('button', { name: '素材', exact: true }));
    expect(screen.getByLabelText('字幕のテキスト')).toHaveValue('見どころ');
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    expect(screen.queryByLabelText('字幕のテキスト')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^字幕を編集：見どころ/ }));
    expect(screen.getByLabelText('字幕のテキスト')).toHaveValue('見どころ');
  });
  it('空の編集は書き出せない', async () => {
    await openEditor();
    expect(screen.getByRole('button', { name: '書き出し', exact: true })).toBeDisabled();
  });
  it('投稿設定を Escape で閉じ、操作元へフォーカスを戻す', async () => {
    const user = await openEditor();
    const trigger = screen.getByRole('button', { name: 'YouTube に投稿', exact: true });
    await user.click(trigger);
    expect(screen.getByLabelText('YouTube のタイトル')).toHaveFocus();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(trigger).toHaveFocus());
    expect(screen.queryByRole('dialog', { name: 'YouTube に投稿' })).not.toBeInTheDocument();
  });
  it('未保存の編集を閉じる前に確認し、キャンセルで保持する', async () => {
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    expect(screen.getByText('未保存の変更あり')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '閉じる' }));
    expect(screen.getByText('変更を保存してから閉じますか？')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '編集に戻る' }));
    expect(screen.getByText('クリップの調整')).toBeInTheDocument();
  });
  it('書き出し前に変更を保存し、保存後の版で書き出す', async () => {
    const user = await openEditor();
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    vi.mocked(api.exportProject).mockImplementation(async (_id, options) => ({
      ...fixture(),
      revision: options.revision,
      output: { id: 'out', revision: options.revision, url: '/output', uploaded: false },
    }));
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    await fireEvent.input(screen.getByLabelText('テキスト'), { target: { value: '字幕' } });
    await user.click(screen.getByRole('button', { name: '書き出し', exact: true }));
    await waitFor(() =>
      expect(api.exportProject).toHaveBeenCalledWith(
        'workspace',
        expect.objectContaining({ revision: 2 })
      )
    );
    expect(api.saveProject).toHaveBeenCalledWith(
      expect.objectContaining({
        revision: 1,
        timeline: expect.objectContaining({
          tracks: expect.arrayContaining([
            expect.objectContaining({
              clips: expect.arrayContaining([expect.objectContaining({ text: '字幕' })]),
            }),
          ]),
        }),
      })
    );
    expect(await screen.findByRole('link', { name: '書き出した動画を保存' })).toHaveAttribute(
      'href',
      '/output'
    );
  });
  it('アップロード設定を取得できなければ公開設定を推測せず無効にする', async () => {
    vi.mocked(api.getUploadSettings).mockRejectedValue(new Error('取得失敗'));
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: 'YouTube に投稿', exact: true }));
    expect(
      await screen.findByText('アップロード設定を取得できませんでした。書き出しは利用できます。')
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: '書き出してアップロード' })
    ).not.toBeInTheDocument();
  });
  it('タイムライン操作を元に戻してやり直せる', async () => {
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    expect(screen.getByText('クリップの調整')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '元に戻す' }));
    expect(screen.queryByText('クリップの調整')).not.toBeInTheDocument();
    expect(screen.getByText('保存済み')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'やり直す' }));
    expect(screen.getByText('未保存の変更あり')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^テキスト、開始/ })).toBeInTheDocument();
  });
  it('再生位置で分割し、元に戻せる', async () => {
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    await fireEvent.input(screen.getByRole('slider', { name: '再生位置' }), {
      target: { value: '120' },
    });
    await user.click(screen.getByRole('button', { name: '再生位置で分割' }));
    expect(screen.getAllByRole('button', { name: /^テキスト、開始/ })).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: '元に戻す' }));
    expect(screen.getAllByRole('button', { name: /^テキスト、開始/ })).toHaveLength(1);
  });
  it('複数選択をグループ化し、一緒に選び直せる', async () => {
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    const clips = screen.getAllByRole('button', { name: /^テキスト、開始/ });
    await user.keyboard('[ShiftLeft>]');
    await user.click(clips[0]);
    await user.keyboard('[/ShiftLeft]');
    await user.click(screen.getByText('その他', { exact: true }));
    await user.click(screen.getByRole('button', { name: 'グループ化' }));
    await user.click(clips[0]);
    expect(screen.getByRole('button', { name: 'グループ化' })).toBeEnabled();
  });
  it('音声分離は素材、速度と開始位置を引き継ぎ、元映像を消音する', async () => {
    const data = fixture();
    const asset = {
      id: 'movie',
      name: '試合映像',
      kind: 'video' as const,
      duration_seconds: 5,
      url: '/movie',
    };
    const clip = newClip(asset, 60, 60);
    clip.source_frame = 120;
    clip.speed = 2;
    const track = newTrack('video');
    track.clips = [clip];
    data.timeline.tracks = [track];
    data.assets = [asset];
    vi.mocked(api.getProject).mockResolvedValue(data);
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: /^試合映像、開始/ }));
    await user.click(screen.getByText('その他', { exact: true }));
    await user.click(screen.getByRole('button', { name: '音声を分離' }));
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(api.saveProject).toHaveBeenCalled());
    const saved = vi
      .mocked(api.saveProject)
      .mock.calls[0][0].timeline.tracks.flatMap((item) => item.clips);
    expect(saved).toHaveLength(2);
    expect(saved[0]).toMatchObject({
      kind: 'video',
      muted: true,
      asset_id: 'movie',
      source_frame: 120,
      speed: 2,
    });
    expect(saved[1]).toMatchObject({
      kind: 'audio',
      muted: false,
      asset_id: 'movie',
      source_frame: 120,
      speed: 2,
      group_id: saved[0].group_id,
    });
  });
  it('マーカーの追加・移動・名前を保存し、選択した位置に再生位置を移す', async () => {
    const user = await openEditor();
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    await user.click(screen.getByText('その他', { exact: true }));
    await user.click(screen.getByText('マーカーを編集'));
    await user.click(screen.getByRole('button', { name: '再生位置に追加' }));
    await user.clear(screen.getByLabelText('マーカー名'));
    await user.type(screen.getByLabelText('マーカー名'), '見どころ');
    await fireEvent.input(screen.getByLabelText('位置（フレーム）'), { target: { value: '90' } });
    await user.click(screen.getByRole('button', { name: '見どころへ移動' }));
    expect(screen.getByRole('slider', { name: '再生位置' })).toHaveValue('90');
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(api.saveProject).toHaveBeenCalledWith(
        expect.objectContaining({
          timeline: expect.objectContaining({
            markers: [expect.objectContaining({ name: '見どころ', frame: 90 })],
          }),
        })
      )
    );
    await user.click(screen.getByRole('button', { name: '見どころを削除' }));
    expect(screen.queryByLabelText('マーカー名')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(api.saveProject).toHaveBeenLastCalledWith(
        expect.objectContaining({ timeline: expect.objectContaining({ markers: [] }) })
      )
    );
  });
  it('ソロの切替は元のトラック消音設定を変更しない', async () => {
    const data = fixture();
    const first = newTrack('video');
    first.name = '映像 1';
    const second = newTrack('audio');
    second.name = '音声 2';
    second.muted = true;
    data.timeline.tracks = [first, second];
    vi.mocked(api.getProject).mockResolvedValue(data);
    const user = await openEditor();
    await user.click(screen.getByLabelText('映像 1のトラック操作'));
    await user.click(screen.getByLabelText('音声 2のトラック操作'));
    const mutes = screen.getAllByRole('checkbox', { name: '音消し' });
    await user.click(screen.getByRole('button', { name: '映像 1をソロ' }));
    expect(screen.getByRole('button', { name: '映像 1をソロ' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    expect(mutes[0]).not.toBeChecked();
    expect(mutes[1]).toBeChecked();
    await user.click(screen.getByRole('button', { name: '映像 1をソロ' }));
    expect(mutes[0]).not.toBeChecked();
    expect(mutes[1]).toBeChecked();
    expect(screen.getByText('保存済み')).toBeInTheDocument();
  });
  it('クリップをキーボードで前後・別トラックに移動する', async () => {
    const data = fixture();
    const clip = newClip(null, 60, 60);
    const first = newTrack('video');
    first.clips = [clip];
    first.name = '映像 1';
    const second = newTrack('video');
    second.name = '映像 2';
    data.timeline.tracks = [first, second];
    vi.mocked(api.getProject).mockResolvedValue(data);
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    const user = await openEditor();
    const element = screen.getByRole('button', { name: /^テキスト、開始/ });
    element.focus();
    await user.keyboard('{ArrowRight}{ArrowDown}');
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(api.saveProject).toHaveBeenCalled());
    const tracks = vi.mocked(api.saveProject).mock.calls[0][0].timeline.tracks;
    expect(tracks[0].clips).toHaveLength(0);
    expect(tracks[1].clips[0].start_frame).toBe(61);
  });
  it('クリップを別の映像トラックへドラッグして保存する', async () => {
    const data = fixture();
    const clip = newClip(null, 60, 60);
    const first = newTrack('video');
    first.clips = [clip];
    first.name = '映像 1';
    const second = newTrack('video');
    second.name = '映像 2';
    data.timeline.tracks = [first, second];
    vi.mocked(api.getProject).mockResolvedValue(data);
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    const user = await openEditor();
    const element = screen.getByRole('button', { name: /^テキスト、開始/ });
    Object.defineProperty(element.parentElement, 'clientWidth', { value: 100 });
    Object.defineProperty(element, 'setPointerCapture', { value: vi.fn() });
    vi.spyOn(document, 'elementFromPoint').mockReturnValue(
      screen.getByLabelText('映像 2のクリップ')
    );
    await fireEvent.pointerDown(element, { button: 0, pointerId: 1, clientX: 10, clientY: 10 });
    await fireEvent.pointerUp(element, { pointerId: 1, clientX: 10, clientY: 50 });
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(api.saveProject).toHaveBeenCalled());
    expect(vi.mocked(api.saveProject).mock.calls[0][0].timeline.tracks[1].clips[0].id).toBe(
      clip.id
    );
    vi.restoreAllMocks();
  });
  it('未保存の変更を保存して閉じる', async () => {
    const user = await openEditor();
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    await user.click(screen.getByRole('button', { name: '閉じる' }));
    await user.click(screen.getByRole('button', { name: '保存して閉じる' }));
    await waitFor(() => expect(api.saveProject).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByLabelText('編集タイトル')).not.toBeInTheDocument());
  });
  it('保存に失敗したら編集を残し、確認画面にエラーを表示する', async () => {
    const user = await openEditor();
    vi.mocked(api.saveProject).mockRejectedValue(new Error('保存エラー'));
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    await user.click(screen.getByRole('button', { name: '閉じる' }));
    await user.click(screen.getByRole('button', { name: '保存して閉じる' }));
    expect(await screen.findAllByText('保存エラー')).not.toHaveLength(0);
    expect(screen.getByRole('button', { name: '編集に戻る' })).toBeInTheDocument();
  });
  it('未保存の変更を破棄して閉じる', async () => {
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    await user.click(screen.getByRole('button', { name: '閉じる' }));
    await user.click(screen.getByRole('button', { name: '変更を破棄' }));
    expect(screen.queryByRole('dialog', { name: '動画編集' })).not.toBeInTheDocument();
    expect(api.saveProject).not.toHaveBeenCalled();
  });
  it('録画クリップの移動に字幕が追従し、元に戻すと両方が戻る', async () => {
    const data = fixture();
    const asset = {
      id: 'movie',
      name: '試合映像',
      kind: 'video' as const,
      duration_seconds: 5,
      url: '/movie',
    };
    const clip = newClip(asset, 60, 60);
    const track = newTrack('video');
    track.clips = [clip];
    data.assets = [asset];
    data.timeline.tracks = [track];
    data.timeline.captions = [
      { id: 'caption', clip_id: clip.id, start_frame: 90, end_frame: 120, text: '字幕' },
    ];
    vi.mocked(api.getProject).mockResolvedValue(data);
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: /^試合映像、開始/ }));
    await fireEvent.input(screen.getByLabelText('開始フレーム'), { target: { value: '120' } });
    await user.click(screen.getByRole('button', { name: /^字幕を編集：字幕/ }));
    await waitFor(() => expect(screen.getByLabelText('開始')).toHaveValue(150));
    await user.click(screen.getByRole('button', { name: '元に戻す' }));
    expect(screen.getByLabelText('開始')).toHaveValue(90);
    await user.click(screen.getByRole('button', { name: 'やり直す' }));
    expect(screen.getByLabelText('開始')).toHaveValue(150);
  });
  it('字幕の時刻を手で変更すると紐付けを解除して固定する', async () => {
    const data = fixture();
    const asset = {
      id: 'movie',
      name: '試合映像',
      kind: 'video' as const,
      duration_seconds: 5,
      url: '/movie',
    };
    const clip = newClip(asset, 60, 60);
    const track = newTrack('video');
    track.clips = [clip];
    data.assets = [asset];
    data.timeline.tracks = [track];
    data.timeline.captions = [
      { id: 'caption', clip_id: clip.id, start_frame: 90, end_frame: 120, text: '字幕' },
    ];
    vi.mocked(api.getProject).mockResolvedValue(data);
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    const user = await openEditor();
    await user.click(screen.getByRole('button', { name: /^試合映像、開始/ }));
    await user.click(screen.getByRole('button', { name: /^字幕を編集：字幕/ }));
    await fireEvent.input(screen.getByLabelText('開始'), { target: { value: '95' } });
    await user.click(screen.getByRole('button', { name: /^試合映像、開始/ }));
    await fireEvent.input(screen.getByLabelText('開始フレーム'), { target: { value: '120' } });
    await user.click(screen.getByRole('button', { name: /^字幕を編集：字幕/ }));
    expect(screen.getByLabelText('開始')).toHaveValue(95);
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(api.saveProject).toHaveBeenCalledWith(
        expect.objectContaining({
          timeline: expect.objectContaining({
            captions: [expect.objectContaining({ clip_id: null, start_frame: 95 })],
          }),
        })
      )
    );
  });
  it('書き出しとアップロードの待機状態を表示する', async () => {
    vi.mocked(api.getProject).mockResolvedValue(withClip());
    const user = await openEditor();
    let finishExport: (value: Project) => void = () => {};
    let finishUpload: (value: Project) => void = () => {};
    vi.mocked(api.exportProject).mockReturnValue(
      new Promise((resolve) => {
        finishExport = resolve;
      })
    );
    vi.mocked(api.uploadProject).mockReturnValue(
      new Promise((resolve) => {
        finishUpload = resolve;
      })
    );
    await user.click(screen.getByRole('button', { name: 'YouTube に投稿' }));
    await user.click(screen.getByRole('button', { name: '書き出してアップロード' }));
    expect(
      screen.getByText('動画を書き出しています。完了までお待ちください。')
    ).toBeInTheDocument();
    const result = {
      ...fixture(),
      output: { id: 'out', revision: 1, url: '/out', uploaded: false },
    };
    finishExport(result);
    await screen.findByText('動画をアップロードしています。完了までお待ちください。');
    finishUpload({ ...result, output: { ...result.output, uploaded: true } });
    expect(await screen.findByText('書き出してアップロードしました')).toBeInTheDocument();
  });
  it('日付を含むタイトルからパス区切りのない既定ファイル名を作る', async () => {
    const data = withClip();
    data.title = '11/16 バトル';
    vi.mocked(api.getProject).mockResolvedValue(data);
    const user = await openEditor();
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    await fireEvent.input(screen.getByLabelText('編集タイトル'), {
      target: { value: '11/18 新しい動画' },
    });
    await user.click(screen.getByRole('button', { name: '書き出し', exact: true }));
    await waitFor(() =>
      expect(api.exportProject).toHaveBeenCalledWith(
        'workspace',
        expect.objectContaining({ filename: '11-18 新しい動画.mp4' })
      )
    );
    expect(screen.queryByLabelText('ファイル名')).not.toBeInTheDocument();
  });
  it('倍率とスナップを選び、選択クリップを末尾へ複製する', async () => {
    const user = await openEditor();
    await user.selectOptions(screen.getByLabelText('拡大率'), '4');
    expect(screen.getByLabelText('拡大率')).toHaveValue('4');
    const snapping = screen.getByRole('checkbox', { name: 'スナップ' });
    expect(snapping).toBeChecked();
    await user.click(snapping);
    expect(snapping).not.toBeChecked();
    await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
    await user.click(screen.getByText('その他', { exact: true }));
    await user.click(screen.getByRole('button', { name: '選択を複製' }));
    expect(screen.getAllByRole('button', { name: /^テキスト、開始/ })).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: '元に戻す' }));
    expect(screen.getAllByRole('button', { name: /^テキスト、開始/ })).toHaveLength(1);
  });
  it('拡大後のドラッグは表示幅に合わせてフレームへ変換し、マーカーに吸着する', async () => {
    const data = fixture();
    const clip = newClip(null, 60, 60);
    const track = newTrack('video');
    track.name = '映像';
    track.clips = [clip];
    data.timeline.tracks = [track];
    data.timeline.markers = [{ id: 'marker', frame: 95, name: '目印' }];
    vi.mocked(api.getProject).mockResolvedValue(data);
    vi.mocked(api.saveProject).mockImplementation(async (project) => ({ ...project, revision: 2 }));
    const user = await openEditor();
    await user.selectOptions(screen.getByLabelText('拡大率'), '2');
    const element = screen.getByRole('button', { name: /^テキスト、開始/ });
    const lane = screen.getByLabelText('映像のクリップ');
    Object.defineProperty(lane, 'clientWidth', { value: 200 });
    Object.defineProperty(element, 'setPointerCapture', { value: vi.fn() });
    vi.spyOn(document, 'elementFromPoint').mockReturnValue(lane);
    await fireEvent.pointerDown(element, { button: 0, pointerId: 1, clientX: 0 });
    await fireEvent.pointerMove(element, { pointerId: 1, clientX: 10 });
    await fireEvent.pointerUp(element, { pointerId: 1, clientX: 10 });
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(api.saveProject).toHaveBeenCalled());
    expect(
      vi.mocked(api.saveProject).mock.calls[0][0].timeline.tracks[0].clips[0].start_frame
    ).toBe(95);
  });
});

function recordings() {
  vi.mocked(api.listRecordingGroups).mockResolvedValue({
    groups: [
      {
        day: '2026-11-18',
        slot: '20:00:00',
        match: 'バンカラマッチ',
        recordings: ['r1', 'r2'].map((id) => ({
          id,
          filename: id + '.mp4',
          started_at: null,
          rule: null,
          duration_seconds: null,
          project_id: null,
          kill: 1,
          death: 2,
          special: 3,
          result_url: null,
        })),
      },
    ],
  });
}
it('グループと個別録画を未保存の編集に即時反映し、破棄できる', async () => {
  recordings();
  const user = await openEditor();
  await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
  await user.click(screen.getByRole('button', { name: '動画選択' }));
  const group = screen.getByRole('checkbox', { name: /バンカラマッチ/ });
  expect(group).not.toBeChecked();
  await user.click(group);
  expect(api.previewSelection).toHaveBeenCalledWith(
    expect.objectContaining({
      timeline: expect.objectContaining({
        tracks: [expect.objectContaining({ clips: [expect.objectContaining({ kind: 'text' })] })],
      }),
    }),
    ['r1', 'r2']
  );
  await user.click(screen.getByRole('checkbox', { name: /r1.mp4/ }));
  expect(group).toBePartiallyChecked();
  expect(screen.getByRole('checkbox', { name: /r2.mp4/ })).toBeChecked();
  await user.click(screen.getByRole('button', { name: '閉じる' }));
  await user.click(screen.getByRole('button', { name: '変更を破棄' }));
  expect(api.saveProject).not.toHaveBeenCalled();
});
function withClip(): Project {
  const project = fixture();
  const track = newTrack('video');
  track.clips.push(newClip(null, 0, 60));
  project.timeline.tracks.push(track);
  return project;
}
it('投稿側だけでタイトル・公開設定・タグを指定する', async () => {
  vi.mocked(api.getProject).mockResolvedValue(withClip());
  const user = await openEditor();
  vi.mocked(api.exportProject).mockResolvedValue({
    ...fixture(),
    output: { id: 'out', revision: 1, url: '/out', uploaded: false },
  });
  vi.mocked(api.uploadProject).mockResolvedValue(fixture());
  await user.click(screen.getByRole('button', { name: 'YouTube に投稿' }));
  expect(screen.queryByLabelText('ファイル名')).not.toBeInTheDocument();
  await user.type(screen.getByLabelText(/タグ/), 'スプラトゥーン3, 記録');
  await user.selectOptions(screen.getByLabelText('公開設定'), 'unlisted');
  await user.click(screen.getByRole('button', { name: '書き出してアップロード' }));
  await waitFor(() =>
    expect(api.uploadProject).toHaveBeenCalledWith('workspace', 1, 'テスト動画', 'unlisted', [
      'スプラトゥーン3',
      '記録',
    ])
  );
});

it('字幕追加メニューを閉じ、端のドラッグを一度で元に戻せる', async () => {
  const user = await openEditor();
  const menu = screen.getByLabelText('タイムラインに追加');
  await user.click(menu);
  await user.click(screen.getByRole('button', { name: '＋ 字幕' }));
  expect(menu.closest('details')).not.toHaveAttribute('open');
  const handle = screen.getByLabelText('字幕の終了を調整');
  Object.defineProperty(handle.closest('.lane'), 'clientWidth', { value: 600 });
  Object.defineProperty(handle, 'setPointerCapture', { value: vi.fn() });
  await fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientX: 180 });
  await fireEvent.pointerMove(handle, { pointerId: 1, clientX: 240 });
  await fireEvent.pointerUp(handle, { pointerId: 1 });
  expect(screen.getByRole('spinbutton', { name: '終了', exact: true })).toHaveValue(240);
  await user.click(screen.getByRole('button', { name: '元に戻す' }));
  expect(screen.getByRole('spinbutton', { name: '終了', exact: true })).toHaveValue(180);
});

it('右クリックから分割してもUndoで元のクリップへ戻せる', async () => {
  const user = await openEditor();
  await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
  await fireEvent.input(screen.getByRole('slider', { name: '再生位置', exact: true }), {
    target: { value: '120' },
  });
  await fireEvent.contextMenu(screen.getByRole('button', { name: /^テキスト、開始/ }), {
    clientX: 300,
    clientY: 300,
  });
  await user.click(screen.getByRole('menuitem', { name: '再生位置で分割' }));
  expect(screen.getAllByRole('button', { name: /^テキスト、開始/ })).toHaveLength(2);
  await user.click(screen.getByRole('button', { name: '元に戻す' }));
  expect(screen.getAllByRole('button', { name: /^テキスト、開始/ })).toHaveLength(1);
});

it('新しい編集は確認後に空になり、録画は引き続き選べる', async () => {
  recordings();
  vi.mocked(api.getProject).mockResolvedValue(withClip());
  vi.mocked(api.resetWorkspace).mockResolvedValue(fixture());
  const user = await openEditor();
  await user.click(screen.getByRole('button', { name: '新しい編集' }));
  await user.click(screen.getByRole('button', { name: 'キャンセル', exact: true }));
  expect(api.resetWorkspace).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: '新しい編集' }));
  await user.click(screen.getByRole('button', { name: '新しい編集を始める' }));
  expect(api.resetWorkspace).toHaveBeenCalledWith(1);
  expect(screen.getByRole('button', { name: '書き出し', exact: true })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: '動画選択' }));
  expect(screen.getByRole('checkbox', { name: /r1.mp4/ })).not.toBeChecked();
});
it('元録画の削除は確認後だけ行い、未保存の変更と別の録画を保持する', async () => {
  recordings();
  vi.mocked(api.deleteRecording)
    .mockRejectedValueOnce(new Error('削除できません'))
    .mockResolvedValue({ ...fixture(), revision: 2 });
  const user = await openEditor();
  await user.click(screen.getByRole('button', { name: '＋ テキスト' }));
  await user.click(screen.getByRole('button', { name: '動画選択' }));
  await user.click(screen.getByRole('checkbox', { name: /r1.mp4/ }));
  const remove = screen.getByRole('button', { name: 'r1.mp4の元録画を削除' });
  await user.click(remove);
  await user.click(screen.getByRole('button', { name: 'キャンセル', exact: true }));
  expect(api.deleteRecording).not.toHaveBeenCalled();
  await user.click(remove);
  await user.click(screen.getByRole('button', { name: '元録画を削除', exact: true }));
  expect(await screen.findByRole('alert')).toHaveTextContent('削除できません');
  expect(screen.getByRole('checkbox', { name: /r1.mp4/ })).toBeChecked();
  await user.click(remove);
  await user.click(screen.getByRole('button', { name: '元録画を削除', exact: true }));
  expect(api.deleteRecording).toHaveBeenCalledWith('r1', 1);
  expect(screen.queryByRole('checkbox', { name: /r1.mp4/ })).not.toBeInTheDocument();
  expect(screen.getByRole('checkbox', { name: /r2.mp4/ })).toBeEnabled();
  expect(screen.getByText('未保存の変更あり')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /^テキスト、開始/ })).toBeInTheDocument();
  expect(api.saveProject).not.toHaveBeenCalled();
});

it('自動保存した動画選択と字幕を次に開いたときに復元する', async () => {
  recordings();
  let stored = { ...fixture(), autosave: true };
  vi.mocked(api.getProject).mockImplementation(async () => structuredClone(stored));
  vi.mocked(api.saveProject).mockImplementation(async (draft) => {
    stored = { ...structuredClone(draft), revision: draft.revision + 1 };
    return structuredClone(stored);
  });
  const user = userEvent.setup();
  const first = render(EditingProjects, { props: { open: true } });
  await user.click(await screen.findByRole('checkbox', { name: /r2.mp4/ }));
  await user.click(screen.getByLabelText('タイムラインに追加'));
  await user.click(screen.getByRole('button', { name: '＋ 字幕' }));
  await user.type(screen.getByLabelText('字幕のテキスト'), '見どころ');
  await waitFor(() => expect(stored.timeline.captions[0]?.text).toBe('見どころ'), {
    timeout: 3500,
  });
  expect(stored.battles.map((battle) => battle.id)).toEqual(['r2']);
  first.unmount();
  render(EditingProjects, { props: { open: true } });
  expect(await screen.findByRole('checkbox', { name: /r2.mp4/ })).toBeChecked();
  expect(screen.getByRole('checkbox', { name: /r1.mp4/ })).not.toBeChecked();
  expect(screen.getByRole('button', { name: /^字幕を編集：見どころ/ })).toBeInTheDocument();
});
