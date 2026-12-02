"use client";

import * as React from "react";
import { AlertTriangle, CheckCircle2, GitCompare, Loader2, MinusCircle, ShieldAlert, TrendingUp } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useJobs } from "@/lib/hooks/use-jobs";
import { resumesApi } from "@/lib/api/resumes";
import { versionLabel } from "@/lib/agent-text";
import { cn } from "@/lib/utils";
import type { ChangeVerdict, ResumeVersion, VersionReviewResult } from "@/types/resume";

const VERDICT_STYLE: Record<ChangeVerdict, { label: string; className: string }> = {
  helps_match: { label: "Helps match", className: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  safe: { label: "Safe, no effect", className: "bg-slate-50 text-slate-600 border-slate-200" },
  needs_review: { label: "Check this", className: "bg-amber-50 text-amber-700 border-amber-200" },
  possible_hallucination: { label: "Not in profile", className: "bg-red-50 text-red-700 border-red-200" },
  lost_job_keyword: { label: "Lost job keyword", className: "bg-orange-50 text-orange-700 border-orange-200" },
};

const selectClass =
  "h-9 w-full rounded-md border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

export function VersionReview({ resumeId, versions }: { resumeId: string; versions: ResumeVersion[] }) {
  const { jobs } = useJobs();
  const newest = versions[0];
  const [compareVersionId, setCompareVersionId] = React.useState(newest?.id ?? "");
  const [baseVersionId, setBaseVersionId] = React.useState(
    newest?.parent_version_id ?? versions[1]?.id ?? ""
  );
  const [jobId, setJobId] = React.useState(newest?.target_job_id ?? "");
  const [isReviewing, setIsReviewing] = React.useState(false);
  const [review, setReview] = React.useState<VersionReviewResult | null>(null);

  if (versions.length < 2) return null;

  const runReview = async () => {
    if (!baseVersionId || !compareVersionId || baseVersionId === compareVersionId) {
      toast.error("Pick two different versions.");
      return;
    }
    setIsReviewing(true);
    try {
      const result = await resumesApi.reviewVersions(resumeId, {
        base_version_id: baseVersionId,
        compare_version_id: compareVersionId,
        job_id: jobId || undefined,
      });
      setReview(result);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Review failed.");
    } finally {
      setIsReviewing(false);
    }
  };

  const versionOption = (version: ResumeVersion) => (
    <option key={version.id} value={version.id}>
      {versionLabel(version.version_number)}
      {version.change_summary ? ` – ${version.change_summary.slice(0, 40)}` : ""}
    </option>
  );

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base flex items-center gap-2">
          <GitCompare className="h-4 w-4 text-primary" /> Compare versions & check for invented content
        </CardTitle>
        <CardDescription className="text-xs">
          The review agent compares two versions, rates every change, and flags any line your profile does not back up.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-4 items-end">
          <label className="space-y-1 text-xs font-medium">
            Older version
            <select className={selectClass} value={baseVersionId} onChange={(e) => setBaseVersionId(e.target.value)}>
              <option value="">Choose…</option>
              {versions.map(versionOption)}
            </select>
          </label>
          <label className="space-y-1 text-xs font-medium">
            Newer version
            <select className={selectClass} value={compareVersionId} onChange={(e) => setCompareVersionId(e.target.value)}>
              {versions.map(versionOption)}
            </select>
          </label>
          <label className="space-y-1 text-xs font-medium">
            For job (optional)
            <select className={selectClass} value={jobId} onChange={(e) => setJobId(e.target.value)}>
              <option value="">No job – audit only</option>
              {jobs.map((job) => (
                <option key={job.id} value={job.id}>
                  {job.title}
                </option>
              ))}
            </select>
          </label>
          <Button onClick={runReview} disabled={isReviewing}>
            {isReviewing ? <Loader2 className="h-4 w-4 mr-1 animate-spin" /> : <GitCompare className="h-4 w-4 mr-1" />}
            {isReviewing ? "Reviewing…" : "Review"}
          </Button>
        </div>

        {review && <ReviewResult review={review} />}
      </CardContent>
    </Card>
  );
}

function ReviewResult({ review }: { review: VersionReviewResult }) {
  const verdictOk = review.hallucination_free;
  const scores = review.scores;
  return (
    <div className="space-y-4">
      <div
        className={cn(
          "rounded-lg border p-3.5 text-[15px] flex gap-2",
          verdictOk ? "bg-emerald-50 border-emerald-200 text-emerald-900" : "bg-red-50 border-red-200 text-red-900"
        )}
      >
        {verdictOk ? <CheckCircle2 className="h-4 w-4 mt-0.5 shrink-0" /> : <ShieldAlert className="h-4 w-4 mt-0.5 shrink-0" />}
        <div>
          <p className="font-semibold">{review.verdict}</p>
          <p className="text-sm mt-0.5">
            {verdictOk
              ? "No invented content: every new line is backed by the profile or the older version."
              : `${review.counts.possible_hallucination} line(s) are not backed by the profile.`}
          </p>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-4 text-[15px]">
        {scores && (
          <div className="rounded-lg border p-3">
            <p className="text-sm text-muted-foreground">How much of the job the resume shows ({review.job?.title})</p>
            <p className="text-2xl font-semibold tabular-nums">
              {scores.base ?? "–"}% → {scores.compare ?? "–"}%
            </p>
            {scores.change != null && (
              <p className={cn("text-sm", scores.change >= 0 ? "text-emerald-700" : "text-red-700")}>
                <TrendingUp className="inline h-3 w-3 mr-0.5" />
                {scores.change >= 0 ? "+" : ""}
                {scores.change} points
              </p>
            )}
          </div>
        )}
        <Stat label="Helpful changes" value={review.counts.helps_match} tone="text-emerald-700" />
        <Stat label="To check / lost keywords" value={review.counts.needs_review + review.counts.lost_job_keyword} tone="text-amber-700" />
        <Stat label="Not in profile" value={review.counts.possible_hallucination} tone="text-red-700" />
      </div>

      {scores && scores.profile_base != null && (
        <p className="text-sm text-muted-foreground">
          The score above reads only each version&apos;s own text, so it shows the real effect of the changes. Profile-based
          match: {scores.profile_base}% → {scores.profile_compare ?? "–"}% (built mostly from the whole profile, so it barely
          changes between versions).
        </p>
      )}
      {scores && scores.newly_missing && scores.newly_missing.length > 0 && (
        <p className="text-sm text-red-700">
          No longer shown in the newer version: <span>{scores.newly_missing.join(", ")}</span>
        </p>
      )}
      {scores && scores.newly_covered.length > 0 && (
        <p className="text-sm text-muted-foreground">
          Newly covered requirements: <span className="text-foreground">{scores.newly_covered.join(", ")}</span>
        </p>
      )}
      {scores && scores.compare_missing.length > 0 && (
        <p className="text-sm text-muted-foreground">
          Still missing: <span className="text-foreground">{scores.compare_missing.slice(0, 8).join(", ")}</span>
        </p>
      )}

      <div className="rounded-lg border divide-y">
        {review.changes.length === 0 && <p className="p-3 text-[15px] text-muted-foreground">No content changes between these versions.</p>}
        {review.changes.map((change, index) => {
          const style = VERDICT_STYLE[change.verdict];
          return (
            <div key={index} className="p-3.5 flex flex-col sm:flex-row gap-3 sm:items-start">
              <span className={cn("shrink-0 rounded border px-2 py-0.5 text-xs font-medium w-fit", style.className)}>
                {change.verdict === "possible_hallucination" && <AlertTriangle className="inline h-3 w-3 mr-1" />}
                {change.kind === "removed" && <MinusCircle className="inline h-3 w-3 mr-1" />}
                {style.label}
              </span>
              <div className="min-w-0">
                <p className={cn("text-[15px] leading-snug", change.kind === "removed" && "line-through text-muted-foreground")}>{change.line}</p>
                <p className="text-sm text-muted-foreground mt-1">{change.reason}</p>
              </div>
            </div>
          );
        })}
      </div>

      <details className="text-sm text-muted-foreground">
        <summary className="cursor-pointer">How the agent decided ({review.steps.length} steps)</summary>
        <ol className="list-decimal pl-5 mt-2 space-y-1">
          {review.steps.map((step, index) => (
            <li key={index}>
              <span className="font-medium text-foreground capitalize">{step.step}:</span> {step.detail}
            </li>
          ))}
        </ol>
      </details>
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: number; tone: string }) {
  return (
    <div className="rounded-lg border p-3">
      <p className="text-sm text-muted-foreground">{label}</p>
      <p className={cn("text-2xl font-semibold tabular-nums", tone)}>{value}</p>
    </div>
  );
}
