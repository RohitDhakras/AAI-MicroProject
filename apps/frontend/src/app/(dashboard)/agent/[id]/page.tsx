"use client";

import * as React from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Cpu, FileDiff, ListChecks, Loader2, Sparkles, Target } from "lucide-react";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ErrorState } from "@/components/shared/error-state";
import {
  EscalationCard,
  MatchBreakdownView,
  PlanSteps,
  ResumeDownload,
  RunStatusBadge,
  ScoreProgress,
  TrailList,
} from "@/components/agent/agent-ui";
import { agentApi } from "@/lib/api/agent";
import { tailoringApi } from "@/lib/api/tailoring";
import { describeEvent, latestMatch, toolCalls, versionLabel } from "@/lib/agent-text";
import { useJobs } from "@/lib/hooks/use-jobs";
import { useResumes } from "@/lib/hooks/use-resumes";
import { cn } from "@/lib/utils";

const MAX_EVIDENCE_ROUNDS = 3;

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  const queryClient = useQueryClient();
  const runQuery = useQuery({
    queryKey: ["agent-run", id],
    queryFn: () => agentApi.getRun(id),
    refetchInterval: (q) => (q.state.data?.status === "running" ? 1500 : false),
  });
  const running = runQuery.data?.status === "running";
  const eventsQuery = useQuery({
    queryKey: ["agent-run-events", id],
    queryFn: () => agentApi.getEvents(id),
    refetchInterval: running ? 1500 : false,
  });
  const { jobs } = useJobs();
  const { resumes } = useResumes();
  const [busy, setBusy] = React.useState<string | null>(null);

  const run = runQuery.data;
  const events = React.useMemo(() => eventsQuery.data ?? [], [eventsQuery.data]);
  const artifacts = run?.result_data?.artifacts ?? {};
  const baseId = artifacts.base_version_id ?? null;
  const resultId = run?.applied_resume_version_id ?? null;
  const startScore = baseId && artifacts.version_scores ? artifacts.version_scores[baseId] ?? null : null;
  const match = React.useMemo(() => latestMatch(events), [events]);
  const trail = React.useMemo(() => events.map(describeEvent), [events]);
  const calls = React.useMemo(() => toolCalls(events), [events]);
  const job = jobs.find((j) => j.id === run?.job_id);

  const ownerOf = React.useCallback(
    (versionId: string | null) => {
      if (!versionId) return null;
      for (const r of resumes) {
        const v = (r.versions ?? []).find((x) => x.id === versionId);
        if (v) return { resumeId: r.id, title: r.title, version: v.version_number };
      }
      return null;
    },
    [resumes]
  );
  const result = ownerOf(resultId);
  const base = ownerOf(baseId);

  const diffQuery = useQuery({
    queryKey: ["agent-run-diff", baseId, resultId],
    queryFn: () => tailoringApi.getVersionDiff(baseId!, resultId!),
    enabled: Boolean(baseId && resultId && baseId !== resultId && !running),
  });

  const answer = async (action: string) => {
    setBusy(action);
    try {
      await agentApi.respond(id, action);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["agent-run", id] }),
        queryClient.invalidateQueries({ queryKey: ["agent-run-events", id] }),
        queryClient.invalidateQueries({ queryKey: ["agent-runs"] }),
      ]);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not send your answer");
    } finally {
      setBusy(null);
    }
  };

  if (runQuery.isError) {
    return <ErrorState title="Run not found" message="This run does not exist or belongs to another account." onRetry={() => runQuery.refetch()} />;
  }
  if (!run) {
    return (
      <div className="flex items-center gap-2 text-sm text-slate-500 p-8">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading run…
      </div>
    );
  }

  const escalation = run.pending_escalation;
  const rounds = Number(artifacts.human_rounds ?? 0);
  const lines = diffQuery.data?.line_diffs ?? [];
  const changed = lines.filter((l) => l.type !== "UNCHANGED");

  return (
    <div className="space-y-6 max-w-7xl mx-auto">
      <div className="space-y-3">
        <Link href="/agent" className="inline-flex items-center gap-1.5 text-sm text-slate-500 hover:text-slate-800 dark:hover:text-slate-200">
          <ArrowLeft className="h-4 w-4" /> All runs
        </Link>
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100 truncate">
              {job?.title ?? "Tailoring run"}
            </h1>
            <p className="text-sm text-slate-500 dark:text-slate-400">
              {job?.company ? `${job.company} · ` : ""}Started {new Date(run.created_at).toLocaleString()}
              {base ? ` · from ${base.title} ${versionLabel(base.version)}` : ""}
            </p>
          </div>
          <RunStatusBadge status={run.status} className="text-sm px-3 py-1 self-start sm:self-auto" />
        </div>
      </div>

      {escalation && run.status === "awaiting_human" && (
        <EscalationCard escalation={escalation} busy={busy} roundsLeft={MAX_EVIDENCE_ROUNDS - rounds} onAnswer={answer} />
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2 rounded-2xl">
          <CardHeader className="pb-2">
            <CardTitle className="text-base flex items-center gap-2"><Target className="h-4 w-4 text-blue-600" /> Match score</CardTitle>
          </CardHeader>
          <CardContent className="space-y-6">
            <ScoreProgress start={startScore} best={run.best_score_pct ?? match.score} target={run.target_score_pct} />
            {result && !running ? (
              <div className="rounded-xl border border-emerald-200 dark:border-emerald-900/60 bg-emerald-50/60 dark:bg-emerald-950/20 p-4 flex flex-col gap-3">
                <div className="flex items-start gap-2.5">
                  <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0 mt-0.5" />
                  <div>
                    <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                      New version saved: {result.title} {versionLabel(result.version)}
                    </p>
                    <p className="text-xs text-slate-600 dark:text-slate-400">Every change was checked against your profile by Truth Guard.</p>
                  </div>
                </div>
                <div className="pl-7"><ResumeDownload resumeId={result.resumeId} versionId={resultId!} label="Download as" /></div>
              </div>
            ) : running ? (
              <p className="flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" /> Working on it…</p>
            ) : null}
          </CardContent>
        </Card>

        <Card className="rounded-2xl lg:row-span-2">
          <CardHeader className="pb-3">
            <CardTitle className="text-base flex items-center gap-2"><ListChecks className="h-4 w-4 text-blue-600" /> Plan</CardTitle>
            <CardDescription>Each step must pass its check before the next one starts.</CardDescription>
          </CardHeader>
          <CardContent>
            <PlanSteps plan={run.plan ?? []} running={running} />
          </CardContent>
        </Card>

        <Card className="lg:col-span-2 rounded-2xl">
          <CardContent className="pt-6">
            <Tabs defaultValue="trail">
              <TabsList>
                <TabsTrigger value="trail">What happened</TabsTrigger>
                <TabsTrigger value="match">Match details</TabsTrigger>
                <TabsTrigger value="changes">Changes</TabsTrigger>
                <TabsTrigger value="tools">Tool calls (MCP)</TabsTrigger>
              </TabsList>
              <TabsContent value="trail" className="pt-5">
                <TrailList lines={trail} />
              </TabsContent>
              <TabsContent value="match" className="pt-5">
                <MatchBreakdownView breakdown={match.breakdown} items={match.items} />
              </TabsContent>
              <TabsContent value="changes" className="pt-5">
                {!resultId || resultId === baseId ? (
                  <p className="text-sm text-slate-500">No new version yet.</p>
                ) : diffQuery.isLoading ? (
                  <p className="flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" /> Comparing versions…</p>
                ) : (
                  <div className="space-y-3">
                    <p className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                      <FileDiff className="h-4 w-4" /> {diffQuery.data?.added_lines ?? 0} lines added, {diffQuery.data?.removed_lines ?? 0} removed
                    </p>
                    <div className="rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden text-[13px] font-mono max-h-[420px] overflow-y-auto">
                      {changed.length === 0 && <p className="p-3 text-slate-500">No text changes.</p>}
                      {changed.map((l, i) => (
                        <div
                          key={i}
                          className={cn(
                            "px-3 py-1 whitespace-pre-wrap",
                            l.type === "ADD"
                              ? "bg-emerald-50 text-emerald-900 dark:bg-emerald-950/30 dark:text-emerald-200"
                              : "bg-red-50 text-red-800 line-through decoration-red-300 dark:bg-red-950/30 dark:text-red-200"
                          )}
                        >
                          {l.type === "ADD" ? "+ " : "− "}
                          {l.content}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </TabsContent>
              <TabsContent value="tools" className="pt-5">
                <p className="mb-3 text-xs text-slate-500 dark:text-slate-400">
                  Every step is a tool on the ResumeForge MCP server. The Executor calls it with the run’s working memory and
                  gets the result back.
                </p>
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="text-left text-xs text-slate-500 border-b border-slate-200 dark:border-slate-800">
                        <th className="py-2 pr-3 font-medium">Tool</th>
                        <th className="py-2 pr-3 font-medium">Attempt</th>
                        <th className="py-2 pr-3 font-medium">Result</th>
                        <th className="py-2 pr-3 font-medium">Transport</th>
                        <th className="py-2 font-medium">Time</th>
                      </tr>
                    </thead>
                    <tbody>
                      {calls.map((c) => (
                        <tr key={c.seq} className="border-b border-slate-100 dark:border-slate-800/60">
                          <td className="py-2 pr-3 font-mono text-xs text-slate-800 dark:text-slate-200">{c.tool}</td>
                          <td className="py-2 pr-3 tabular-nums">{c.attempt}</td>
                          <td className="py-2 pr-3">
                            {c.ok ? (
                              <span className="text-emerald-600 font-medium">ok</span>
                            ) : (
                              <span className="text-red-600 font-medium">{c.error ?? "failed"}</span>
                            )}
                          </td>
                          <td className="py-2 pr-3 text-xs">
                            {c.simulated ? (
                              <span className="text-slate-500">simulated</span>
                            ) : c.viaMcp ? (
                              <span className="inline-flex items-center gap-1 text-blue-700 dark:text-blue-300"><Cpu className="h-3 w-3" /> MCP</span>
                            ) : (
                              <span className="text-slate-500">direct</span>
                            )}
                          </td>
                          <td className="py-2 text-xs text-slate-500">{new Date(c.at).toLocaleTimeString()}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>
      </div>

      {run.status === "succeeded" && !resultId && (
        <p className="flex items-center gap-2 text-sm text-slate-500"><Sparkles className="h-4 w-4" /> The run ended without creating a new version.</p>
      )}
    </div>
  );
}
