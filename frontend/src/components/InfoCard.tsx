// What we know about the video before downloading anything.

import type { VideoInfo } from "../types";
import { formatDuration } from "../util";

export function InfoCard({ info }: { info: VideoInfo }) {
  // One line per resolution: "2160p60 AV1, 1080p60 H.264 / VP9 ..."
  const byP = new Map<string, Set<string>>();
  for (const v of info.variants) {
    const key = `${v.p ?? "?"}p${v.fps && v.fps > 31 ? Math.round(v.fps) : ""}`;
    if (!byP.has(key)) byP.set(key, new Set());
    byP.get(key)!.add(v.codec ?? "codec unknown");
  }
  const best = info.variants[0];
  const date = info.upload_date && /^\d{8}$/.test(info.upload_date)
    ? `${info.upload_date.slice(0, 4)}-${info.upload_date.slice(4, 6)}-${info.upload_date.slice(6)}` : null;
  return (
    <div className="card info-card">
      {info.thumbnail && <img className="info-thumb" src={info.thumbnail} alt="" />}
      <div className="info-text">
        <div className="info-title" title={info.title}>{info.title}</div>
        <div className="info-meta">
          <span className={"badge small platform-" + info.platform.id}>{info.platform.name}</span>
          {info.uploader && <span>{info.uploader}</span>}
          <span>{formatDuration(info.duration)}</span>
          {date && <span>{date}</span>}
        </div>
        <div className="info-meta">
          {best ? (
            <span title="The best available source. The codec doesn't matter for re-encoding presets.">
              Source: {best.width && best.height ? `${best.width}×${best.height}` : `${best.p}p`}{best.fps ? ` · ${Math.round(best.fps * 100) / 100} fps` : ""}
              {best.codec ? ` · ${best.codec}` : ""}
            </span>
          ) : <span>{info.has_audio ? "Audio only" : "No formats listed"}</span>}
        </div>
        {byP.size > 0 && (
          <div className="info-variants">
            {[...byP.entries()].map(([k, codecs]) => (
              <span key={k} className="chip" title={[...codecs].join(" / ")}>{k}</span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
