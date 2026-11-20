"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Bot, Loader2, Play, Settings2 } from "lucide-react";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/shared/empty-state";
import { HowItWorks, RunStatusBadge } from "@/components/agent/agent-ui";
import { agentApi } from "@/lib/api/agent";
import { scoreColor, versionLabel } from "@/lib/agent-text";
import { useJobs } from "@/lib/hooks/use-jobs";
import { useResumes } from "@/lib/hooks/use-resumes";
import { cn } from "@/lib/utils";

const selectClass =
  "w-full h-10 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 text-sm text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500";

export default function AgentPage() {
  const router = useRouter();
  const { jobs, isLoading: loadingJobs } = useJobs();
  const { resumes, isLoading: loadingResumes } = useResumes();
  const runsQuery = useQuery({
    queryKey: ["agent-runs"],
    queryFn: agentApi.listRuns,
    refetchInterval: (q) => (q.state.data?.some((r) => r.status === "running") ? 3000 : false),
  });
  const configQuery = useQuery({ queryKey: ["agent-config"], queryFn: agentApi.getConfig, staleTime: 60_000 });

  const [jobId, setJobId] = React.useState("");
  const [versionId, setVersionId] = React.useState("");
  const [target, setTarget] = React.useState(70);
  const [showAdvanced, setShowAdvanced] = React.useState(false);
  const [faultTool, setFaultTool] = React.useState("");
  const [faultMode, setFaultMode] = React.useState("timeout");
  const [starting, setStarting] = React.useState(false);

  const versions = resumes.flatMap((r) =>
    (r.versions ?? []).map((v) => ({ id: v.id, label: `${r.title} · ${versionLabel(v.version_number)}`, ready: Boolean(v.extracted_text) }))
  );
  const jobTitle = React.useCallback(
    (id: string | null) => {
      const j = jobs.find((x) => x.id === id);
      return j ? `${j.title ?? "Untitled job"}${j.company ? ` · ${j.company}` : ""}` : "Job";
    },
    [jobs]
  );

  const start = async () => {
    if (!jobId) {
      toast.error("Choose a job first.");
      return;
    }
    setStarting(true);
    try {
      const run = await agentApi.startRun({
        job_id: jobId,
        target_score_pct: target,
        ...(versionId ? { base_resume_version_id: versionId } : {}),
        ...(faultTool ? { fault_injection: { tool: faultTool, mode: faultMode, affected_attempts: [1] } } : {}),
      });
      router.push(`/agent/${run.id}`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not start the run");
      setStarting(false);
    }
  };

  const runs = runsQuery.data ?? [];
  const noData = !loadingJobs && !loadingResumes && (jobs.length === 0 || resumes.length === 0);

  return (
    <div className="space-y-8 max-w-7xl mx-auto">
      <div className="flex flex-col gap-1">
        <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-slate-100 flex items-center gap-2.5">
          <Bot className="h-7 w-7 text-blue-600" /> Career Agent
        </h1>
        <p className="text-sm text-slate-500 dark:text-slate-400 max-w-2xl">
          Pick a job and a target score. The agent tailors your resume using only facts from your profile, fixes its own
          mistakes, and asks you when the target needs evidence you haven’t added.
        </p>
      </div>

      <HowItWorks />

      <div className="grid gap-6 lg:grid-cols-5">
        <Card className="lg:col-span-2 rounded-2xl">
          <CardHeader>
            <CardTitle className="text-lg">Start a run</CardTitle>
            <CardDescription>Takes a few seconds; you can watch every step.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            {noData ? (
              <div className="rounded-xl border border-dashed border-slate-300 dark:border-slate-700 p-4 text-sm text-slate-600 dark:text-slate-400 space-y-3">
                <p>You need at least one resume and one job description.</p>
                <div className="flex flex-wrap gap-2">
                  {resumes.length === 0 && (
                    <Link href="/resumes/upload">
                      <Button size="sm" variant="outline" className="rounded-lg">Upload a resume</Button>
                    </Link>
                  )}
                  {jobs.length === 0 && (
                    <Link href="/jobs/new">
                      <Button size="sm" variant="outline" className="rounded-lg">Add a job</Button>
                    </Link>
                  )}
                </div>
              </div>
            ) : (
              <>
                <div className="space-y-1.5">
                  <label htmlFor="job" className="text-sm font-medium text-slate-700 dark:text-slate-300">Job</label>
                  <select id="job" className={selectClass} value={jobId} onChange={(e) => setJobId(e.target.value)}>
                    <option value="">Select a job…</option>
                    {jobs.map((j) => (
                      <option key={j.id} value={j.id}>
                        {j.title ?? "Untitled job"}{j.company ? ` · ${j.company}` : ""}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="version" className="text-sm font-medium text-slate-700 dark:text-slate-300">Starting resume</label>
                  <select id="version" className={selectClass} value={versionId} onChange={(e) => setVersionId(e.target.value)}>
                    <option value="">Let the agent choose the best version</option>
                    {versions.filter((v) => v.ready).map((v) => (
                      <option key={v.id} value={v.id}>{v.label}</option>
                    ))}
                  </select>
                </div>
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <label htmlFor="target" className="text-sm font-medium text-slate-700 dark:text-slate-300">Target match score</label>
                    <span className="text-sm font-bold tabular-nums text-blue-600">{target}%</span>
                  </div>
                  <input
                    id="target"
                    type="range"
                    min={10}
                    max={100}
                    step={5}
                    value={target}
                    onChange={(e) => setTarget(Number(e.target.value))}
                    className="w-full accent-blue-600"
                  />
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    A high target may need evidence you haven’t added yet; the agent will tell you what is missing.
                  </p>
                </div>

                {configQuery.data?.fault_injection_enabled && (
                  <div className="rounded-xl border border-slate-200 dark:border-slate-800">
                    <button
                      type="button"
                      onClick={() => setShowAdvanced((v) => !v)}
                      className="flex w-full items-center gap-2 px-3 py-2.5 text-xs font-medium text-slate-600 dark:text-slate-300"
                    >
                      <Settings2 className="h-3.5 w-3.5" /> Developer: simulate a failure
                    </button>
                    {showAdvanced && (
                      <div className="grid grid-cols-2 gap-2 px-3 pb-3">
                        <select className={selectClass} value={faultTool} onChange={(e) => setFaultTool(e.target.value)} aria-label="Step to fail">
                          <option value="">No failure</option>
                          {configQuery.data.tools.map((t) => (
                            <option key={t} value={t}>{t}</option>
                          ))}
                        </select>
                        <select className={selectClass} value={faultMode} onChange={(e) => setFaultMode(e.target.value)} aria-label="Failure type" disabled={!faultTool}>
                          {configQuery.data.fault_modes.map((m) => (
                            <option key={m} value={m}>{m.replace("_", " ")}</option>
                          ))}
                        </select>
                        <p className="col-span-2 text-[11px] text-slate-500">The first attempt of the chosen step fails, so you can watch the agent recover. Marked as simulated in the trail.</p>
                      </div>
                    )}
                  </div>
                )}

                <Button
                  onClick={start}
                  disabled={starting || !jobId}
                  className="w-full h-11 rounded-xl bg-blue-600 hover:bg-blue-700 text-white gap-2"
                >
                  {starting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
                  Start the agent
                </Button>
              </>
            )}
          </CardContent>
        </Card>

        <Card className="lg:col-span-3 rounded-2xl">
          <CardHeader>
            <CardTitle className="text-lg">Your runs</CardTitle>
            <CardDescription>Newest first. Open a run to see what the agent did.</CardDescription>
          </CardHeader>
          <CardContent>
            {runsQuery.isLoading ? (
              <div className="flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" /> Loading…</div>
            ) : runs.length === 0 ? (
              <EmptyState icon={Bot} title="No runs yet" description="Start your first run to tailor a resume for a job." />
            ) : (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800 -mx-2">
                {runs.map((r) => (
                  <li key={r.id}>
                    <Link
                      href={`/agent/${r.id}`}
                      className="flex items-center gap-4 rounded-xl px-2 py-3 hover:bg-slate-50 dark:hover:bg-slate-800/50 transition-colors"
                    >
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100">{jobTitle(r.job_id)}</p>
                        <p className="text-xs text-slate-500">
                          {new Date(r.created_at).toLocaleString()} · target {r.target_score_pct}%
                        </p>
                      </div>
                      <span className={cn("text-sm font-bold tabular-nums w-16 text-right", scoreColor(r.best_score_pct, r.target_score_pct))}>
                        {r.best_score_pct != null ? `${r.best_score_pct.toFixed(1)}%` : "—"}
                      </span>
                      <RunStatusBadge status={r.status} className="w-36 justify-center" />
                      <ArrowRight className="h-4 w-4 text-slate-400 shrink-0" />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
