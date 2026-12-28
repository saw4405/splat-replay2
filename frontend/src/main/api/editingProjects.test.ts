import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  addAsset,
  deleteRecording,
  getUploadSettings,
  listRecordingGroups,
  previewSelection,
  type Project,
  uploadProject,
  type RecordingGroup,
} from './editingProjects';

afterEach(() => vi.unstubAllGlobals());
describe('編集プロジェクト API', () => {
  it('録画を日付・時間枠・マッチごとに取得する', async () => {
    const groups: RecordingGroup[] = [
      {
        day: '2026-11-18',
        slot: '19:00:00',
        match: 'Xマッチ',
        recordings: [
          {
            id: '録画1.mkv',
            filename: '録画1.mkv',
            started_at: '2026-11-18T19:30:00',
            rule: 'ガチエリア',
            duration_seconds: null,
            project_id: null,
            kill: null,
            death: null,
            special: null,
            result_url: null,
          },
        ],
      },
      {
        day: null,
        slot: null,
        match: null,
        recordings: [
          {
            id: '未分類.mp4',
            filename: '未分類.mp4',
            started_at: null,
            rule: null,
            duration_seconds: null,
            project_id: null,
            kill: null,
            death: null,
            special: null,
            result_url: null,
          },
        ],
      },
    ];
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ groups })));
    vi.stubGlobal('fetch', fetch);

    expect(await listRecordingGroups()).toEqual({ groups });
    expect(fetch).toHaveBeenCalledWith('/api/edit-projects/recording-groups', undefined);
  });

  it('元録画の削除時に版を渡し、競合の説明を表示する', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ detail: '版が変わりました' }), { status: 409 })
      );
    vi.stubGlobal('fetch', fetch);
    await expect(deleteRecording('a/b', 2)).rejects.toThrow('版が変わりました');
    expect(fetch).toHaveBeenCalledWith('/api/edit-projects/workspace/recordings/a%2Fb?revision=2', {
      method: 'DELETE',
    });
  });
  it('投稿設定のタグを取得する', async () => {
    const settings = { privacy_status: 'private', tags: ['スプラトゥーン3'] };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(settings))));

    expect(await getUploadSettings()).toEqual(settings);
  });

  it.each([
    { label: '省略時は設定を使う', tags: undefined, expected: undefined },
    { label: 'null は設定を使う', tags: null, expected: null },
    { label: '空配列でタグを外す', tags: [], expected: [] },
    { label: '指定したタグを使う', tags: ['スプラトゥーン3'], expected: ['スプラトゥーン3'] },
  ])('投稿タグの指定を保つ（$label）', async ({ tags, expected }) => {
    const fetch = vi.fn().mockResolvedValue(new Response('{}'));
    vi.stubGlobal('fetch', fetch);

    await uploadProject('project/1', 2, '試合動画', 'unlisted', tags);

    expect(fetch).toHaveBeenCalledWith(
      '/api/edit-projects/project%2F1/upload',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          revision: 2,
          title: '試合動画',
          privacy_status: 'unlisted',
          tags: expected,
        }),
      })
    );
  });
  it('素材をファイル名付きのバイナリとして送る', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(new Response(JSON.stringify({ id: 'a' }), { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    const file = new File(['abc'], '素材.mp4', { type: 'video/mp4' });
    await addAsset(file);
    expect(fetch).toHaveBeenCalledWith('/api/edit-projects/assets', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-Filename': encodeURIComponent(file.name),
      },
      body: file,
    });
  });
  it('選択プレビューに変更前後の選択と未保存のタイトル・タイムラインを渡す', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response('{}'));
    vi.stubGlobal('fetch', fetch);
    const timeline = { fps: 60, width: 1920, height: 1080, tracks: [], captions: [], markers: [] };
    const project: Project = {
      id: 'workspace',
      title: '途中',
      revision: 2,
      completed: false,
      autosave: false,
      timeline_edited: false,
      keep_recordings: true,
      assets: [],
      output: null,
      timeline,
      battles: [
        {
          id: 'a',
          number: 1,
          kill: null,
          death: null,
          special: null,
          result_url: null,
          selected: true,
        },
      ],
    };
    await previewSelection(project, ['b']);
    expect(fetch).toHaveBeenCalledWith(
      '/api/edit-projects/workspace/preview',
      expect.objectContaining({ method: 'POST', body: expect.any(String) })
    );
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      revision: 2,
      title: '途中',
      timeline,
      previous_selected_ids: ['a'],
      selected_ids: ['b'],
    });
  });
});
