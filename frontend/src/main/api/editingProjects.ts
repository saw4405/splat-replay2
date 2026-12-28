import { JSON_HEADERS } from './utils';

export interface Asset {
  id: string;
  name: string;
  kind: 'video' | 'image' | 'audio';
  duration_seconds: number;
  url: string;
}
export interface Transform {
  x: number;
  y: number;
  scale: number;
  rotation: number;
  opacity: number;
  crop_left: number;
  crop_top: number;
  crop_right: number;
  crop_bottom: number;
  brightness: number;
  saturation: number;
  contrast: number;
  blur: number;
  fit_canvas?: boolean;
}
export interface TextStyle {
  font_size: number;
  color: string;
  outline_color: string;
  outline_width: number;
  background_color: string;
  font_family: string;
}
export interface Clip {
  id: string;
  name: string;
  kind: 'video' | 'image' | 'audio' | 'text';
  start_frame: number;
  duration_frames: number;
  asset_id: string | null;
  source_frame: number;
  speed: number;
  speed_segments: { duration_frames: number; speed: number }[];
  text: string;
  style: TextStyle;
  transform: Transform;
  volume: number;
  muted: boolean;
  fade_in_frames: number;
  fade_out_frames: number;
  keyframes: {
    frame: number;
    property: 'x' | 'y' | 'scale' | 'opacity' | 'volume';
    value: number;
  }[];
  transition: {
    kind: 'dissolve' | 'fade' | 'wipe_left' | 'wipe_right';
    duration_frames: number;
  } | null;
  group_id: string | null;
}
export interface Track {
  id: string;
  name: string;
  kind: 'video' | 'audio';
  clips: Clip[];
  muted: boolean;
  hidden: boolean;
  locked: boolean;
}
export interface Caption {
  id: string;
  start_frame: number;
  end_frame: number;
  text: string;
  clip_id: string | null;
}
export interface Marker {
  id: string;
  frame: number;
  name: string;
}
export interface Timeline {
  fps: number;
  width: number;
  height: number;
  tracks: Track[];
  captions: Caption[];
  markers: Marker[];
}
export interface ProjectSummary {
  id: string;
  title: string;
  revision: number;
  completed: boolean;
}
export interface Recording {
  id: string;
  filename: string;
  started_at: string | null;
  rule: string | null;
  duration_seconds: null;
  project_id: string | null;
  kill: number | null;
  death: number | null;
  special: number | null;
  result_url: string | null;
}
export interface RecordingGroup {
  day: string | null;
  slot: string | null;
  match: string | null;
  recordings: Recording[];
}
export interface Battle {
  id: string;
  number: number;
  kill: number | null;
  death: number | null;
  special: number | null;
  result_url: string | null;
  selected: boolean;
  filename?: string | null;
  started_at?: string | null;
  day?: string | null;
  slot?: string | null;
  match?: string | null;
  rule?: string | null;
}
export interface Project extends ProjectSummary {
  autosave: boolean;
  battles: Battle[];
  timeline_edited: boolean;
  keep_recordings: boolean;
  preserve_recordings?: boolean;
  timeline: Timeline;
  assets: Asset[];
  output: {
    id: string;
    revision: number;
    url: string;
    uploaded: boolean;
    upload_status?: 'unknown' | 'uploaded' | 'not_uploaded' | null;
    subtitle_url?: string | null;
  } | null;
}
export interface UploadSettings {
  title?: string;
  privacy_status: 'private' | 'unlisted' | 'public';
  tags?: string[];
}
export interface ExportOptions {
  revision: number;
  filename: string;
  width: number;
  height: number;
  fps: number;
  crf: number;
  subtitle_mode: 'separate' | 'burn' | 'none';
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    const body = await response.text();
    let message = body;
    try {
      const data = JSON.parse(body) as { detail?: string };
      message = data.detail || body;
    } catch {
      /* 文字列のエラーを表示する */
    }
    throw new Error(message || `操作に失敗しました (${response.status})`);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}
const base = '/api/edit-projects';
const projectUrl = (id: string): string => `${base}/${encodeURIComponent(id)}`;
export const listRecordingGroups = (): Promise<{ groups: RecordingGroup[] }> =>
  request(`${base}/recording-groups`);
export const getProject = (id: string): Promise<Project> => request(projectUrl(id));
export const listAssets = (): Promise<{ assets: Asset[] }> => request(`${base}/assets`);
export const getUploadSettings = (): Promise<UploadSettings> => request(`${base}/upload-settings`);
const workspace = projectUrl('workspace');
function draft(project: Project) {
  return {
    revision: project.revision,
    title: project.title,
    timeline: project.timeline,
    selected_ids: project.battles.filter((battle) => battle.selected).map((battle) => battle.id),
  };
}
export const saveProject = (project: Project): Promise<Project> =>
  request(workspace, {
    method: 'PUT',
    headers: JSON_HEADERS,
    body: JSON.stringify(draft(project)),
  });
export const previewSelection = (project: Project, selected_ids: string[]): Promise<Project> => {
  const current = draft(project);
  return request(workspace + '/preview', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ ...current, previous_selected_ids: current.selected_ids, selected_ids }),
  });
};
export const resetWorkspace = (revision: number): Promise<Project> =>
  request(workspace + '/reset', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ revision }),
  });
export const deleteRecording = (id: string, revision: number): Promise<Project> =>
  request(workspace + '/recordings/' + encodeURIComponent(id) + '?revision=' + revision, {
    method: 'DELETE',
  });
export const addAsset = (file: File): Promise<Asset> =>
  request(`${base}/assets`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/octet-stream',
      'X-Filename': encodeURIComponent(file.name),
    },
    body: file,
  });
export const exportProject = (id: string, options: ExportOptions): Promise<Project> =>
  request(`${projectUrl(id)}/export`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(options),
  });
export const uploadProject = (
  id: string,
  revision: number,
  title: string,
  privacy_status: UploadSettings['privacy_status'],
  tags?: string[] | null
): Promise<Project> =>
  request(`${projectUrl(id)}/upload`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ revision, title, privacy_status, tags }),
  });
export const resolveProjectUpload = (
  id: string,
  revision: number,
  uploaded: boolean
): Promise<Project> =>
  request(`${projectUrl(id)}/upload/resolve`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ revision, uploaded }),
  });
