"use client";

import { Briefcase, GitBranch, Star } from "lucide-react";
import type { ResumeVersion } from "@/types/resume";

interface TailoringMeta {
  job_title?: string | null;
  company?: string | null;
  based_on_version?: string | null;
  summary_updated?: boolean;
  skills_added?: string[];
  skills_moved_up?: boolean;
  highlighted?: string[];
  relevant_entries?: { kind: string; name: string; job_skills_shown: string[] }[];
  change_count?: number;
}

/** Tailoring notes saved with a version (job, base version, what was emphasised). */
export function tailoringMetaOf(version: ResumeVersion): TailoringMeta | null {
  const snapshot = version.structured_snapshot as { tailoring?: TailoringMeta } | null | undefined;
  return snapshot?.tailoring ?? null;
}

/** One line for the version list: "For Junior Full-Stack Developer · from v1.2". */
export function TailoringLine({ version, versions }: { version: ResumeVersion; versions: ResumeVersion[] }) {
  const meta = tailoringMetaOf(version);
  const parent = versions.find((v) => v.id === version.parent_version_id);
  const basedOn = meta?.based_on_version ?? parent?.version_number;
  if (!meta?.job_title && !basedOn) return null;
  return (
    <p className="text-[11px] text-primary mt-1 line-clamp-1">
      {meta?.job_title && <>For {meta.job_title}</>}
      {meta?.job_title && basedOn && " · "}
      {basedOn && <>from {basedOn}</>}
    </p>
  );
}

/** Panel for the selected version: what it is for and what it puts forward. */
export function TailoringInfo({ version, versions }: { version: ResumeVersion; versions: ResumeVersion[] }) {
  const meta = tailoringMetaOf(version);
  const parent = versions.find((v) => v.id === version.parent_version_id);
  if (!meta && !parent) return null;
  const basedOn = meta?.based_on_version ?? parent?.version_number;
  const entries = meta?.relevant_entries ?? [];
  return (
    <div className="rounded-lg border border-primary/20 bg-primary/5 p-3 mt-3 text-xs space-y-2">
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {meta?.job_title && (
          <span className="flex items-center gap-1">
            <Briefcase className="h-3.5 w-3.5 text-primary" />
            <span className="font-medium text-foreground">Tailored for:</span> {meta.job_title}
            {meta.company ? ` at ${meta.company}` : ""}
          </span>
        )}
        {basedOn && (
          <span className="flex items-center gap-1">
            <GitBranch className="h-3.5 w-3.5 text-primary" />
            <span className="font-medium text-foreground">Based on:</span> {basedOn}
          </span>
        )}
      </div>

      {entries.length > 0 && (
        <div>
          <p className="font-medium text-foreground flex items-center gap-1">
            <Star className="h-3.5 w-3.5 text-primary" /> Projects and roles that match this job
          </p>
          <ul className="mt-1 space-y-0.5">
            {entries.map((entry) => (
              <li key={entry.kind + entry.name}>
                <span className="text-foreground">{entry.name}</span>{" "}
                <span className="text-muted-foreground">({entry.kind}) shows {entry.job_skills_shown.join(", ")}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {meta && (
        <ul className="text-muted-foreground space-y-0.5">
          {meta.highlighted && meta.highlighted.length > 0 && <li>Highlighted: {meta.highlighted.join(", ")}</li>}
          {meta.skills_added && meta.skills_added.length > 0 && <li>Skills added from profile: {meta.skills_added.join(", ")}</li>}
          {meta.skills_moved_up && <li>Job-relevant skills moved to the front</li>}
          {meta.summary_updated && <li>Summary pointed at this job</li>}
        </ul>
      )}
    </div>
  );
}
