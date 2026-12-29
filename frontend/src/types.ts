// Shapes of the data the local server sends (see backend/magpie/app.py).

export interface Purpose {
  id: "watch" | "discord" | "audio" | "custom";
  label: string;
  hint: string;
  presets: string[]; // first = default
  default_quality: string;
}

export interface Preset {
  id: string;
  label: string;
  kind: "video" | "audio";
  ext: string;
  description: string;
  reencode: boolean;
  windows_preview: boolean;
  cover_art: boolean;
}

export interface Catalog {
  purposes: Purpose[];
  presets: Record<string, Preset>;
  qualities: string[];
  large_file_bytes: number;
  typical_rates: Record<string, Record<string, number>>; // preset -> quality -> bytes/s (rough, for batches)
  // Clip Trimmer
  trim_presets: TrimPresetInfo[];
  trim_cards: string[];      // The Trimmer's cards (the presets' groups), in order
  fit_sizes: number[];
  fit_limits: [number, number];
}

// --- Clip Trimmer -------------------------------------------------------------

export interface TrimPresetInfo {
  id: string;
  label: string;
  group: "discord" | "fast" | "hq" | "audio" | "original" | "custom";   // the card
  kind: "video" | "audio";
  description: string;
}

/** settings.trimmer: the last choices. */
export interface TrimmerSettings {
  preset: string;          // fit | fast_1080 | fast_720 | hq | mp3 | wav | m4a | original | a custom one
  fast: string;            // the Fast export card's size: fast_1080 | fast_720
  audio: string;           // the Audio only card's format: mp3 | wav | m4a
  more: string;            // the Custom export card's format: h264_pcm | dnxhr_sq | dnxhr_hq | h264
  size_mb: number;
  hq_gpu: boolean;
  join: boolean;
  /** Export all: merge every clip into one video, in the strip's order. */
  merge: boolean;
  dest_mode: "next" | "folder";
  dest: string | null;
}

/** Per-clip choices sent with a trim (engine/trim_local.clean_options). */
export interface TrimOptions {
  size_mb?: number;
  audio?: string;          // auto | mix | separate | none | t<n>
  join?: boolean;
  gpu?: boolean;
}

export interface TrimOutputInfo {
  segments: [number, number][];
  ext: string;
  duration: number;
  estimate: number | null;
  seconds: number | null;
  summary: string;
  limit_bytes: number | null;
  snap: { cut: number; earlier: number; note: string; nearby: number[] } | null;
  concat_copy: boolean;
  /** A merge: which clip (in order) each segment comes from. */
  src_index: number[] | null;
}

/** /api/trim/plan with merge: the one merged file. */
export interface MergePlanRow {
  plan: TrimPlanInfo;
  name: string;
  dest: string;
}

export interface TrimPlanInfo {
  ok: boolean;
  error: string;
  preset: string;
  label: string;
  description: string;
  notes: string[];
  warnings: string[];
  outputs: TrimOutputInfo[];
  estimate: number | null;
  seconds: number | null;
  audio: { mode: "mix" | "separate" | "one" | "none"; tracks: number[]; note: string; warning: string; labels: string[] };
  join: boolean;
  fit: { ok: boolean; label?: string; reason?: string; max_seconds?: number | null; limit_bytes: number } | null;
}

export interface TrimPreviewState {
  mode: "direct" | "proxy";
  src: string | null;
  status: "queued" | "running" | "done" | "error";
  percent?: number | null;
  error?: string | null;
  reason: string;
  file_id?: string;
}

export interface Settings {
  download_dir: string | null;
  recent_dirs: string[];
  filename_template: string;
  subfolder_template: string;
  purpose: Purpose["id"];
  audio_preset: string;
  quality: string;           // Watch quality
  discord_mb: number;        // Discord ready: size target in MB
  join_segments?: boolean;   // several segments -> one joined clip
  custom_preset: string;     // Custom export: h264_pcm | dnxhr_sq | dnxhr_hq | original
  custom_quality: string;
  trim_mode: "precise" | "fast";
  advanced_open?: boolean;   // the "Advanced options" sections are unfolded
  embed_thumbnail: boolean;
  preview_volume: number; // 0..1, the preview player only
  preview_muted: boolean;
  downloads_height: number; // Downloads panel height in px
  concurrency: number;
  batch_delay_seconds: number;
  use_archive: boolean;
  batch_playlist_subfolder: boolean;
  batch_index_prefix: boolean;
  batch_keep_order: boolean;
  ask_every_time: boolean;
  platform_dirs: Record<string, string>;
  cookies: Record<string, CookieChoice>;
  update_channel: "stable" | "nightly";
  update_check: boolean;
  app_update_check: boolean;
  watch_clipboard: boolean;
  youtube_ipv4: boolean;
  last_tab: ToolTab;
  start_on?: "home" | "last";   // what MAGPIE shows at start: Home (default) or the last tab used
  welcome_message?: boolean;    // the pop-up when MAGPIE opens (welcome.tsx); false = "Don't show again"
  welcome_done?: boolean;       // the first-run welcome on Home was closed
  converter: ConverterSettings;
  trimmer?: TrimmerSettings;
  trim_template?: string;
  ripper?: RipperSettings;
  design?: DesignSettings;
  touchup?: TouchUpSettings;
  [key: string]: unknown;
}

/** Touch Up's remembered choices (settings.touchup). */
export interface TouchUpSettings {
  format: "png" | "webp" | "jpg";
  quality: number;
  lossless: boolean;
  jpg_background: string;
  size_mode: "as_is" | "width" | "percent";
  size_value: number;
  dest_mode: "next" | "folder";
  dest: string | null;
  view_bg: "checker" | "black" | "white" | "grey";
  tolerance: number;          // background removal
  wand_tolerance: number;
  color: string;              // the Brush's colour, the second one (X swaps them), and the last ones used
  color2: string;
  recent_colors: string[];
}

/** The Design Ripper's remembered choices (settings.design). */
export interface DesignSettings {
  formats: DesignFormat[];
  dest_mode: "site" | "folder";
  dest: string | null;
  font_preview: boolean;     // draw font samples with the site's own font file (off by default)
}

export type DesignFormat = "ase" | "gpl" | "css" | "json" | "png" | "txt";

/** The Image Ripper's limits (Settings page) and remembered choices (its tab). */
export interface RipperSettings {
  max_image_mb: number;
  max_images: number;
  max_total_mb: number;
  full_size: boolean;
  save_as: "original" | "png" | "jpg";
  dest_mode: "site" | "folder";
  dest: string | null;
  hide_tiny: boolean;
  min_width: number;
  sort: "page" | "size" | "dims";
}

export type RipSource = "img" | "css" | "meta" | "icon" | "svg" | "link" | "page";

/** One image found by a scan (backend ripper/scan.py Image.public()). */
export interface RipImage {
  id: string;
  url: string;              // where the bytes came from (the full-size link when one was found)
  page_url: string;         // what the page used ("" for inline SVG / data:)
  source: RipSource;
  sources: RipSource[];
  order: number;
  note: string;
  alt: string;
  other_sizes: { url: string; descriptor: string }[];
  optional: boolean;
  deep: boolean;
  status: "pending" | "loading" | "done" | "failed" | "duplicate" | "skipped";
  error: string;
  full_size: boolean;
  type: string;             // "PNG", "JPG", "SVG"... ("" until loaded)
  ext: string;
  width: number | null;
  height: number | null;
  size: number;
  animated: boolean;
  dup_of: string | null;
  src: string | null;       // /ripper/<id> once loaded
  name: string;             // a file name stem from the URL ("" = none usable)
}

export interface RipScanSummary {
  id: string;
  url: string;
  final_url: string;
  site: string;
  title: string;
  status: "running" | "done" | "stopped" | "error";
  phase: "page" | "css" | "images" | "deep" | "browse" | "collect" | "done";
  modes: ("quick" | "deep" | "browse")[];
  error: string;
  wall: { kind: "bot_check" | "login"; reason: string } | null;
  note: string;
  counts: { found: number; loaded: number; failed: number; pending: number; duplicates: number; skipped: number };
  total_bytes: number;
  limit: string;
  created: number;
  finished: number | null;
}

export interface RipScan extends RipScanSummary {
  images: RipImage[];
}

export type ToolTab = "downloader" | "converter" | "trimmer" | "ripper" | "design" | "touchup";
export type ConvGroup = "image" | "video" | "audio" | "gif";

/** The Converter's remembered choices (settings.converter). */
export interface ConverterSettings {
  targets: Partial<Record<"image" | "video" | "audio", string>>; // per kind of file; video may pick gif_anim or audio
  options: Partial<Record<ConvGroup, ConvOptions>>;
  dest_mode: "next" | "folder";
  dest: string | null;
}

export interface ConvOptions {
  // image
  quality?: number | string; // a number for images, a resolution ("original", "1080"...) for video
  keep_alpha?: boolean;
  background?: string;
  svg_width?: number | null; // null/absent = the SVG's own width (at least 1024)
  resize?: { mode: "none" | "fit" | "percent"; width?: number; height?: number; percent?: number };
  // video ("quality" is a string there)
  force_encode?: boolean;
  // audio
  bitrate?: number | null;
  sample_rate?: "keep" | 44100 | 48000;
  // gif
  fps?: number;
  width?: number;
  speed?: number;            // 0.25 .. 4
  crop?: { x: number; y: number; w: number; h: number } | null;   // fractions of the picture
  loop?: boolean;
  start?: number | null;
  end?: number | null;
  [key: string]: unknown;
}

/** What ffprobe told MAGPIE about a local file (backend engine/convert.py summarize()). */
export interface MediaInfo {
  name: string;
  ext: string;
  size: number | null;
  container: string;
  kind: "image" | "video" | "audio" | "unknown";
  duration: number | null;
  video: { index: number; codec: string | null; width: number | null; height: number | null; pix_fmt: string | null; fps: number | null } | null;
  audio: { index: number; codec: string | null; channels: number | null; sample_rate: number | null; bit_rate: number | null }[];
  subtitles: { index: number; codec: string | null }[];
  cover: { index: number; codec: string | null } | null;
  animated: boolean;
  frames: number | null;
  alpha: boolean;
  tile_grid: boolean;
  svg: boolean;
  tags: Record<string, string>;
}

/** A file the user added (dialog, drop or typed path), known to the server by an opaque id. */
export interface LocalFile {
  id: string;
  name: string;
  folder: string;
  size: number;
  kind: MediaInfo["kind"];
  groups: ConvGroup[];
  error: string | null;
  info: MediaInfo | null;
  thumb: string | null; // /local-thumb/<id>
  src: string | null;   // /local/<id>
  exists: boolean;
}

export interface ConvPlan {
  ok: boolean;
  error: string;
  group: ConvGroup | "";
  mode: "image" | "remux" | "partial" | "encode" | "copy" | "gif" | "";
  badge: string;
  reason: string;
  target: string;
  ext: string;
  notes: string[];
  warnings: string[];
  estimate: number | null;
  duration: number | null;
  lane: string;
  width: number | null;
  height: number | null;
  raster_width: number | null;
}

/** A platform's login choice. Only the choice and the file path are stored, never cookie contents. */
export interface CookieChoice {
  mode: "none" | "firefox" | "file";
  path?: string;
}

export interface AppUpdate { current: string; latest: string | null; portable: boolean }

/** The engine update (yt-dlp from PyPI), backend/magpie/updater.py. */
export interface UpdateState {
  status: "idle" | "checking" | "available" | "current" | "updating" | "done" | "error";
  channel: "stable" | "nightly";
  current: string | null;
  latest: string | null;
  old: string | null;
  new: string | null;
  message: string;
  output: string[];
  checked: number | null;
  last_check: number;
  daily_check: boolean;
}

export interface AppState {
  version: string;
  settings: Settings;
  catalog: Catalog;
  suggested_download_dir: string;
  desktop: boolean;
  tools: { ffmpeg: boolean; deno: boolean; nvenc: boolean | null };   // nvenc: null = still being checked (SSE "tools" brings the answer)
  jobs: Job[];
  batches: Batch[];
  update: UpdateState;
  /** A newer MAGPIE on GitHub (latest = null: none). null = this build has no address to check. */
  app_update: AppUpdate | null;
  engine?: string | null;   // the installed yt-dlp version (Home status line)
  firefox_profile: boolean;
  cookie_platforms: string[];
}

export interface Variant {
  p: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  codec: string | null;
  tbr?: number;
}

export interface VideoInfo {
  id: string;
  url: string;
  webpage_url: string;
  platform: { id: string; name: string; supported: boolean };
  title: string;
  uploader: string | null;
  duration: number | null;
  thumbnail: string | null; // proxied /preview/... path
  upload_date: string | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  has_audio: boolean;
  variants: Variant[];
  start_time: number | null; // from ?t= in the link
}

export interface PreviewInfo {
  kind: "file" | "hls" | "embed" | "none" | "local"; // local: a file on this computer (Trimmer)
  src: string | null;
  thumbnail: string | null;
  embed: { provider: "youtube"; video_id: string } | null;
  format_id?: string;
  height?: number | null;
}

export type InfoResponse =
  | {
      kind: "video";
      item_id: string;
      info: VideoInfo;
      preview: PreviewInfo;
      video_with_list: boolean;
      rates: Record<string, Record<string, number>>; // preset -> quality -> bytes/second
    }
  | { kind: "playlist"; url: string; platform: string; video_with_list?: boolean }
  | { kind: "multi"; urls: { url: string; platform: string }[] };

export interface ApiErrorBody {
  code: string;
  message: string;
  detail: string;
  suggest_update: boolean;
}

export interface Job {
  id: string;
  title: string;
  platform: string;
  thumbnail: string | null;
  status: "queued" | "running" | "done" | "error" | "cancelled";
  stage: string;
  label: string;
  percent: number | null;
  speed: string | null;
  out_bytes: number | null;
  path: string | null;
  size: number | null;
  method: string | null;
  warnings: string[];
  error: ApiErrorBody | null;
  created: number;
  finished: number | null;
  eta: number | null; // seconds left in this stage (rough)
  preset: string;
  quality: string;
  start: number | null;
  end: number | null;
  dest: string;
  batch: string | null;
  batch_item: string | null;
  // Every tool's jobs share the panel
  tool: "downloader" | "converter" | "trimmer" | "ripper" | "design" | "touchup";
  target_label: string | null;
  badge: string | null;
  file_id: string | null;
  part?: string;           // Trimmer: "1 of 3" when one clip makes several files
  count?: number | null;   // Image Ripper: images in this download
  page_url?: string | null;
  merge?: boolean;         // Trimmer: several clips merged into this one file
  joined?: boolean;        // Downloader: several segments joined into this one file
}

export interface Segment {
  id: number;
  start: number;
  end: number | null; // null = to the end (length unknown)
}

// --- batches ---------------------------------------------------------------

/** One row of a playlist listing or a pasted list of links (before downloading). */
export interface Entry {
  index: number; // playlist position / position in the pasted list, from 1
  url: string;
  id?: string | null;
  extractor?: string | null;
  archived: boolean; // already in the download archive
  title: string;
  uploader?: string | null;
  duration: number | null;
  thumbnail: string | null; // proxied /preview/... path
  platform: string;
  status: string; // ok | private | deleted | login | live | upcoming | nolink | playlist | unsupported | error | pending
  note: string;
  detail?: string;
  selectable: boolean;
}

/** A playlist or pasted list in the batch view, before "Download". */
export interface BatchDraft {
  opened: number; // when the list was opened: a new list gets a fresh view (selection, filters)
  kind: "playlist" | "multi";
  url: string | null;
  title: string;
  uploader?: string | null;
  platform: string;
  total: number | null;
  more: boolean;
  listId: string | null;
  entries: Entry[];
}

/** Per-item choices that differ from the batch's (format, quality, in/out). */
export interface Override {
  preset?: string;
  quality?: string;
  size_mb?: number;        // Discord ready: this item's own size target
  segments?: { start: number | null; end: number | null }[];
}

export type BatchItemStatus = "waiting" | "running" | "paused" | "done" | "skipped" | "failed" | "cancelled";

export interface BatchItem {
  id: string;
  index: number;
  url: string;
  title: string;
  platform: string;
  uploader: string | null;
  duration: number | null;
  thumbnail: string | null;
  status: BatchItemStatus;
  reason: string;
  error: ApiErrorBody | null;
  percent: number | null;
  label: string;
  job_ids: string[];
  paths: string[];
  warnings: string[];
  custom_trim: boolean;
  preset: string;
  quality: string;
  segments: { start: number | null; end: number | null }[];
}

export interface Batch {
  id: string;
  title: string;
  kind: "playlist" | "multi";
  status: "running" | "paused" | "cancelled" | "done";
  dest: string;
  options: Record<string, unknown>;
  created: number;
  finished: number | null;
  counts: Record<BatchItemStatus | "total", number>;
  items: BatchItem[];
}

// --- history (backend/magpie/history.py) -----------------------------------

export interface HistoryEntry {
  id: string;
  created: number;
  finished: number | null;
  status: "done" | "error";
  url: string;
  title: string;
  platform: string;
  preset: string | null;
  quality: string | null;
  start: number | null;
  end: number | null;
  path: string | null;
  size: number | null;
  dest: string | null;
  method: string | null;
  error: { code: string; message: string } | null;
  warnings: string[];
  batch_id: string | null;
  exists: boolean;
  tool: "downloader" | "converter" | "trimmer" | "ripper" | "design" | "touchup";
  options: {
    count?: number; save_as?: string; site?: string; modes?: string[];   // Image Ripper
    formats?: string[];                                                  // Design Ripper
    width?: number; height?: number;                                     // Touch Up
    target?: string; group?: ConvGroup; label?: string; options?: ConvOptions & TrimOptions; dest_mode?: string;
    preset?: string; segments?: [number | null, number | null][];   // Trimmer
    merge?: { path: string; segments: [number | null, number | null][]; audio: string }[];   // a Trimmer merge
  };
}

export interface HistoryBatchItem {
  item_id: string;
  index: number;
  url: string;
  title: string;
  platform: string;
  status: string;
  reason: string;
  preset: string | null;
  quality: string | null;
  segments: { start: number | null; end: number | null }[];
  paths: string[];
}

export interface HistoryBatch {
  id: string;
  created: number;
  finished: number | null;
  title: string;
  kind: "playlist" | "multi";
  status: string;
  dest: string | null;
  options: Record<string, unknown>;
  counts: Record<string, number>;
  live: boolean;
  items?: HistoryBatchItem[];
}

// ---- Design Ripper: the report built by backend design/report.py ----------------------

export interface DesignColor {
  hex: string;
  rgb: string;
  hsl: string;
  alpha: number;
  role: "background" | "surface" | "text" | "muted text" | "accent" | "border" | "other";
  share: number | null;       // part of the page it covers (Deep scan), 0-1
  count: number;
  uses: string[];
  where: string[];
  vars: string[];             // custom properties that hold it
  sources: string[];
  label: string;              // a readable text colour on it
  main: boolean;
  in_use: boolean;            // false: only written in the CSS
}

export interface ImageColor { hex: string; rgb: string; hsl: string; share: number; label: string }

export interface FontRole {
  role: string;
  label: string;
  family: string;
  font_id: string;
  how: string;
  stack: string[];
  weight: number;
  weight_name: string;
  style: string;
  size_px: number | null;
  size_rem: number | null;
  size_guessed: boolean;
  line_height: number | string | null;
  letter_spacing: string | null;
  transform: string | null;
  sample: string;
  measured: boolean;
}

export interface FontFamily {
  id: string;
  family: string;
  site_name: string;
  source: "google" | "adobe" | "fontshare" | "self" | "system" | "generic" | "unknown";
  source_label: string;
  category: string;
  link: string;               // built by the server from fixed templates ("" = none)
  link_label: string;
  roles: string[];
  used_weights: number[];
  site_weights: number[];
  variable: [number, number] | null;
  google_weights: number[];
  google_missing: number[];
  styles: string[];
  loaded: boolean | null;
  declared: boolean;
  icon_font: boolean;
  designer: string;           // from the font file: text only, never a link
  foundry: string;
  license_url: string;
  version: string;
  copyright: string;
  file_family: string;
  file_style: string;
  files: number;
  preview: string;            // a cached font file id ("" = none)
}

export interface ContrastRow {
  role: string; label: string; fg: string; bg: string; ratio: number; large: boolean;
  aa: boolean; aa_large: boolean; aaa: boolean; pass: boolean;
}

export interface Token { name: string; value: string; raw: string; hex: string }
export interface CssCount { css: string; count: number }

export interface DesignReport {
  palette: { colors: DesignColor[]; measured: boolean; images: Record<string, ImageColor[]> };
  fonts: { roles: FontRole[]; families: FontFamily[]; summary: string[]; measured: boolean };
  type_scale: { steps: { role: string; label: string; px: number; rem: number; guessed: boolean }[];
                ratio: number | null; ratio_name: string };
  contrast: ContrastRow[];
  tokens: Record<"color" | "size" | "font" | "other", Token[]>;
  effects: { shadows: CssCount[]; gradients: CssCount[]; radii: CssCount[]; measured: boolean };
  layout: { spacing: number[]; max_width: number | string | null;
            breakpoints: { kind: "min" | "max"; px: number; count: number }[]; measured: boolean };
  brand: { site_name: string; title: string; description: string; theme_colors: string[]; mask_color: string;
           images: Partial<Record<"logo" | "favicon" | "apple" | "og" | "hero", string>>; generator: string };
  built_with: { name: string; kind: string; evidence: string }[];
  stats: { stylesheets: number; css_chars: number; rules: number; font_faces: number; font_files: number;
           elements: number; deep: boolean; modes: string[] };
}

export interface DesignScanSummary extends Omit<RipScanSummary, "phase"> {
  kind: "design";
  phase: RipScanSummary["phase"] | "fonts";
}

export interface DesignScan extends DesignScanSummary {
  images: RipImage[];
  design: DesignReport | null;
}
