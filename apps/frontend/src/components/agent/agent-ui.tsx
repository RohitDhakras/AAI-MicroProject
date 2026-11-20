"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Check,
  CircleDashed,
  Download,
  FileText,
  Loader2,
  RotateCcw,
  ShieldCheck,
  UserRound,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { downloadResume } from "@/lib/api/agent";
import { CAUSE_TEXT, STATUS_META, STEP_LABEL, scoreColor, type TrailLine } from "@/lib/agent-text";
import { cn } from "@/lib/utils";
import type { AgentStep, Escalation, MatchBreakdown, MatchItem } from "@/types/agent";

export function RunStatusBadge({ status, className }: { status: string; className?: string }) {
  const meta = STATUS_META[status] ?? { label: status, className: STATUS_META.queued.className };
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap",
        meta.className,
        className
      )}
    >
      {status === "running" && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
      {meta.label}
    </span>
  );
}

/** Start score -> best score against the target, on one bar. */
export function ScoreProgress({
  start,
  best,
  target,
}: {
  start: number | null;
  best: number | null;
  target: number;
}) {
  const clamp = (v: number) => Math.max(0, Math.min(100, v));
  const gain = start != null && best != null ? Math.round((best - start) * 10) / 10 : null;
  return (
    <div className="space-y-3">
      <div className="flex items-end justify-between gap-4">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">Best match</p>
          <p className={cn("text-4xl font-bold tabular-nums leading-none mt-1", scoreColor(best, target))}>
            {best != null ? `${best.toFixed(1)}%` : "—"}
          </p>
        </div>
        <div className="text-right text-sm text-slate-500 dark:text-slate-400 space-y-0.5">
          <p>
            Started at <span className="font-semibold text-slate-700 dark:text-slate-200 tabular-nums">{start != null ? `${start.toFixed(1)}%` : "—"}</span>
          </p>
          <p>
            Target <span className="font-semibold text-slate-700 dark:text-slate-200 tabular-nums">{target}%</span>
          </p>
          {gain != null && gain > 0 && <p className="text-emerald-600 dark:text-emerald-400 font-semibold">+{gain} points</p>}
        </div>
      </div>
      <div className="relative h-3 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden" aria-hidden="true">
        {start != null && (
          <div className="absolute inset-y-0 left-0 bg-slate-300 dark:bg-slate-600" style={{ width: `${clamp(start)}%` }} />
        )}
        {best != null && start != null && best > start && (
          <div
            className="absolute inset-y-0 bg-blue-500"
            style={{ left: `${clamp(start)}%`, width: `${clamp(best) - clamp(start)}%` }}
          />
        )}
        {best != null && start == null && <div className="absolute inset-y-0 left-0 bg-blue-500" style={{ width: `${clamp(best)}%` }} />}
      </div>
      <div className="relative h-4" aria-hidden="true">
        <div className="absolute -top-5 h-5 border-l-2 border-dashed border-slate-500 dark:border-slate-400" style={{ left: `${clamp(target)}%` }} />
        <span className="absolute text-[11px] text-slate-500 -translate-x-1/2" style={{ left: `${clamp(target)}%` }}>
          target
        </span>
      </div>
    </div>
  );
}

/** The seven plan steps with their live state. */
export function PlanSteps({ plan, running }: { plan: AgentStep[]; running: boolean }) {
  const steps = plan.filter((s) => s.status !== "superseded");
  const firstOpen = steps.findIndex((s) => s.status !== "achieved");
  return (
    <ol className="relative space-y-0">
      {steps.map((step, i) => {
        const label = STEP_LABEL[step.tool] ?? { title: step.tool, detail: step.success_criteria };
        const isActive = running && i === firstOpen;
        const state =
          step.status === "achieved" ? "done" : step.status === "failed" ? "failed" : isActive ? "active" : "pending";
        return (
          <li key={step.key} className="relative flex gap-3 pb-4 last:pb-0">
            {i < steps.length - 1 && (
              <span
                className={cn(
                  "absolute left-[13px] top-7 bottom-0 w-px",
                  state === "done" ? "bg-emerald-300 dark:bg-emerald-800" : "bg-slate-200 dark:bg-slate-700"
                )}
                aria-hidden="true"
              />
            )}
            <span
              className={cn(
                "relative z-10 mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-xs font-semibold",
                state === "done" && "border-emerald-500 bg-emerald-500 text-white",
                state === "failed" && "border-red-400 bg-red-50 text-red-600 dark:bg-red-950/50",
                state === "active" && "border-blue-500 bg-blue-50 text-blue-600 dark:bg-blue-950/50",
                state === "pending" && "border-slate-300 bg-white text-slate-400 dark:border-slate-600 dark:bg-slate-900"
              )}
            >
              {state === "done" ? (
                <Check className="h-3.5 w-3.5" />
              ) : state === "failed" ? (
                <X className="h-3.5 w-3.5" />
              ) : state === "active" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                i + 1
              )}
            </span>
            <div className="min-w-0 pt-0.5">
              <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                {label.title}
                {step.attempt_count > 1 && (
                  <span className="ml-2 text-xs font-medium text-amber-600 dark:text-amber-400">
                    {step.attempt_count} attempts
                  </span>
                )}
              </p>
              <p className="text-xs text-slate-500 dark:text-slate-400">{label.detail}</p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** Shown when the agent pauses and asks the person how to continue. */
export function EscalationCard({
  escalation,
  busy,
  roundsLeft,
  onAnswer,
}: {
  escalation: Escalation;
  busy: string | null;
  roundsLeft: number;
  onAnswer: (action: string) => void;
}) {
  const gaps = Array.from(new Set(escalation.gaps ?? []));
  return (
    <div className="rounded-2xl border border-amber-200 dark:border-amber-900/70 bg-amber-50/70 dark:bg-amber-950/25 p-5 sm:p-6 space-y-4">
      <div className="flex items-start gap-3">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-100 dark:bg-amber-900/50 text-amber-700 dark:text-amber-300">
          <AlertTriangle className="h-5 w-5" />
        </span>
        <div className="space-y-1">
          <h3 className="font-semibold text-slate-900 dark:text-slate-100">The agent needs your decision</h3>
          <p className="text-sm text-slate-700 dark:text-slate-300">
            It stopped because {CAUSE_TEXT[escalation.cause] ?? escalation.cause}.
            {escalation.closest_score_pct != null && (
              <>
                {" "}The closest it got is <strong>{escalation.closest_score_pct.toFixed(1)}%</strong> against your target of{" "}
                <strong>{escalation.target_score_pct}%</strong>.
              </>
            )}
          </p>
        </div>
      </div>

      {gaps.length > 0 && (
        <div className="space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            The job asks for these, but your profile shows no evidence
          </p>
          <div className="flex flex-wrap gap-1.5">
            {gaps.map((g) => (
              <span
                key={g}
                className="rounded-lg border border-amber-200 dark:border-amber-800 bg-white dark:bg-slate-900 px-2.5 py-1 text-xs font-medium text-slate-700 dark:text-slate-200"
              >
                {g}
              </span>
            ))}
          </div>
        </div>
      )}

      <p className="flex items-start gap-2 text-xs text-slate-600 dark:text-slate-400">
        <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600" />
        {escalation.authority_limit}
      </p>

      <div className="grid gap-2 sm:grid-cols-3">
        {escalation.options.map((opt) => {
          const disabled = Boolean(busy) || (opt.action === "evidence_added" && roundsLeft <= 0);
          const primary = opt.action === "accept_gap";
          return (
            <button
              key={opt.action}
              type="button"
              disabled={disabled}
              onClick={() => onAnswer(opt.action)}
              className={cn(
                "rounded-xl border p-3 text-left transition-colors disabled:opacity-50 disabled:cursor-not-allowed",
                primary
                  ? "border-blue-600 bg-blue-600 text-white hover:bg-blue-700"
                  : "border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:border-slate-300 dark:hover:border-slate-600"
              )}
            >
              <span className="flex items-center gap-2 text-sm font-semibold">
                {busy === opt.action && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {opt.action === "evidence_added" ? "I added evidence, try again" : opt.action === "accept_gap" ? "Keep the best result" : "Stop this run"}
              </span>
              <span className={cn("mt-1 block text-xs", primary ? "text-blue-100" : "text-slate-500 dark:text-slate-400")}>
                {opt.action === "evidence_added" && roundsLeft <= 0 ? "No retries left for this run." : opt.effect}
              </span>
            </button>
          );
        })}
      </div>
      {escalation.options.some((o) => o.action === "evidence_added") && (
        <p className="text-xs text-slate-500 dark:text-slate-400">
          To add evidence, update your{" "}
          <Link href="/profile" className="font-medium text-blue-600 hover:underline">
            Master Profile
          </Link>{" "}
          (a skill, project or experience you really have), then come back and choose “I added evidence”.
        </p>
      )}
    </div>
  );
}

const TONE_DOT: Record<string, string> = {
  neutral: "bg-slate-300 dark:bg-slate-600",
  good: "bg-emerald-500",
  warn: "bg-amber-500",
  bad: "bg-red-500",
  human: "bg-violet-500",
};

/** The reasoning trail in plain language. */
export function TrailList({ lines }: { lines: TrailLine[] }) {
  if (!lines.length) return <p className="text-sm text-slate-500">No steps recorded yet.</p>;
  return (
    <ol className="space-y-2.5">
      {lines.map((l) => (
        <li key={l.seq} className="flex gap-3 text-sm">
          <span className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", TONE_DOT[l.tone])} aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <p className="text-slate-800 dark:text-slate-200">
              {l.text}
              {l.simulated && (
                <span className="ml-2 rounded bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-500">
                  simulated
                </span>
              )}
            </p>
            <p className="text-[11px] text-slate-400">
              {l.component} · {new Date(l.at).toLocaleTimeString()}
            </p>
          </div>
        </li>
      ))}
    </ol>
  );
}

const BREAKDOWN_LABELS: Array<[keyof MatchBreakdown, string]> = [
  ["required_skills", "Required skills"],
  ["preferred_skills", "Preferred skills"],
  ["experience_relevance", "Experience"],
  ["project_relevance", "Projects"],
  ["semantic_alignment", "Overall similarity"],
];

export function MatchBreakdownView({ breakdown, items }: { breakdown: MatchBreakdown | null; items: MatchItem[] }) {
  const seen = new Set<string>();
  const unique = items.filter((it) => {
    const k = `${it.label}|${it.required}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
  const matched = unique.filter((i) => i.matched);
  const missing = unique.filter((i) => !i.matched);
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <div className="space-y-3">
        <h4 className="text-sm font-semibold text-slate-900 dark:text-slate-100">How the score is made</h4>
        {breakdown ? (
          BREAKDOWN_LABELS.map(([key, label]) => {
            const v = breakdown[key] ?? 0;
            return (
              <div key={key} className="space-y-1">
                <div className="flex justify-between text-xs">
                  <span className="text-slate-600 dark:text-slate-300">{label}</span>
                  <span className="font-semibold tabular-nums text-slate-800 dark:text-slate-200">{v.toFixed(0)}%</span>
                </div>
                <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800">
                  <div className="h-2 rounded-full bg-blue-500" style={{ width: `${Math.min(100, v)}%` }} />
                </div>
              </div>
            );
          })
        ) : (
          <p className="text-sm text-slate-500">Available once the score has been checked.</p>
        )}
      </div>
      <div className="space-y-4">
        <div>
          <h4 className="text-sm font-semibold text-slate-900 dark:text-slate-100 mb-2">
            Covered <span className="text-slate-400 font-normal">({matched.length})</span>
          </h4>
          <div className="flex flex-wrap gap-1.5">
            {matched.map((i) => (
              <span key={`m-${i.label}-${i.required}`} className="rounded-lg bg-emerald-50 dark:bg-emerald-950/40 px-2 py-1 text-xs text-emerald-800 dark:text-emerald-300">
                {i.label}
              </span>
            ))}
          </div>
        </div>
        <div>
          <h4 className="text-sm font-semibold text-slate-900 dark:text-slate-100 mb-2">
            Not covered <span className="text-slate-400 font-normal">({missing.length})</span>
          </h4>
          <div className="flex flex-wrap gap-1.5">
            {missing.map((i) => (
              <span
                key={`x-${i.label}-${i.required}`}
                className={cn(
                  "rounded-lg px-2 py-1 text-xs",
                  i.required
                    ? "bg-red-50 text-red-700 dark:bg-red-950/40 dark:text-red-300"
                    : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                )}
                title={i.required ? "Required" : "Preferred"}
              >
                {i.label}
                {i.required && <span className="ml-1 font-semibold">·req</span>}
              </span>
            ))}
            {!missing.length && <span className="text-xs text-slate-500">Nothing missing.</span>}
          </div>
        </div>
      </div>
    </div>
  );
}

/** PDF / Word download with a template choice. */
export function ResumeDownload({
  resumeId,
  versionId,
  label = "Download",
  compact = false,
}: {
  resumeId: string;
  versionId: string;
  label?: string;
  compact?: boolean;
}) {
  const [template, setTemplate] = React.useState<"classic" | "modern">("modern");
  const [busy, setBusy] = React.useState<string | null>(null);
  const go = async (format: "pdf" | "docx") => {
    setBusy(format);
    try {
      await downloadResume(resumeId, versionId, format, template);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Download failed");
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className={cn("flex flex-wrap items-center gap-2", compact && "gap-1.5")}>
      {!compact && <span className="text-xs font-medium text-slate-500 dark:text-slate-400">{label}</span>}
      <div className="inline-flex rounded-lg border border-slate-200 dark:border-slate-700 p-0.5 text-xs" role="radiogroup" aria-label="Template">
        {(["modern", "classic"] as const).map((t) => (
          <button
            key={t}
            type="button"
            role="radio"
            aria-checked={template === t}
            onClick={() => setTemplate(t)}
            className={cn(
              "rounded-md px-2.5 py-1 font-medium capitalize transition-colors",
              template === t ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900" : "text-slate-600 dark:text-slate-300"
            )}
          >
            {t}
          </button>
        ))}
      </div>
      <Button size="sm" variant="outline" className="h-8 gap-1.5 rounded-lg" disabled={Boolean(busy)} onClick={() => go("pdf")}>
        {busy === "pdf" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
        PDF
      </Button>
      <Button size="sm" variant="outline" className="h-8 gap-1.5 rounded-lg" disabled={Boolean(busy)} onClick={() => go("docx")}>
        {busy === "docx" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileText className="h-3.5 w-3.5" />}
        Word
      </Button>
    </div>
  );
}

export function HowItWorks() {
  const items = [
    { icon: CircleDashed, title: "Plans", text: "Seven steps, each with a check it must pass." },
    { icon: Check, title: "Acts and checks", text: "Runs each step through its MCP tools and verifies the result." },
    { icon: RotateCcw, title: "Replans", text: "Diagnoses failures and retries or takes another route." },
    { icon: UserRound, title: "Asks you", text: "Pauses when the target needs evidence you haven’t given." },
  ];
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {items.map(({ icon: Icon, title, text }) => (
        <div key={title} className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4">
          <Icon className="h-4 w-4 text-blue-600 dark:text-blue-400" />
          <p className="mt-2 text-sm font-semibold text-slate-900 dark:text-slate-100">{title}</p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{text}</p>
        </div>
      ))}
    </div>
  );
}
