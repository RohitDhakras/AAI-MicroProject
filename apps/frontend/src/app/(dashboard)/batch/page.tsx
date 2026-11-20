"use client";

import * as React from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, Loader2, Play, Server, Upload, Users } from "lucide-react";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/shared/empty-state";
import { batchApi } from "@/lib/api/agent";
import { scoreColor } from "@/lib/agent-text";
import { useJobs } from "@/lib/hooks/use-jobs";
import { cn } from "@/lib/utils";

export default function BatchPage() {
  const queryClient = useQueryClient();
  const { jobs } = useJobs();
  const studentsQuery = useQuery({ queryKey: ["batch-students"], queryFn: batchApi.students });
  const workersQuery = useQuery({ queryKey: ["batch-workers"], queryFn: batchApi.workers, refetchInterval: 5000 });
  const tasksQuery = useQuery({
    queryKey: ["batch-tasks"],
    queryFn: () => batchApi.tasks(),
    refetchInterval: (q) => (q.state.data?.some((t) => !["done", "failed"].includes(t.status)) ? 1500 : false),
  });

  const [picked, setPicked] = React.useState<Set<string>>(new Set());
  const [target, setTarget] = React.useState(60);
  const [uploading, setUploading] = React.useState(false);
  const [submitting, setSubmitting] = React.useState(false);
  const fileInput = React.useRef<HTMLInputElement>(null);

  const students = studentsQuery.data ?? [];
  const tasks = tasksQuery.data ?? [];
  const workers = workersQuery.data?.workers ?? [];
  const configured = workersQuery.data?.configured ?? false;
  const alive = workers.filter((w) => w.alive && w.enabled).length;
  const done = tasks.filter((t) => t.status === "done").length;
  const met = tasks.filter((t) => t.result === "met").length;

  const onFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    setUploading(true);
    try {
      const res = await batchApi.uploadStudents(Array.from(files));
      toast.success(`Added ${res.added.length} student${res.added.length === 1 ? "" : "s"}${res.skipped.length ? `, skipped ${res.skipped.length}` : ""}.`);
      await queryClient.invalidateQueries({ queryKey: ["batch-students"] });
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setUploading(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

  const submit = async () => {
    const applications = students.flatMap((s) => Array.from(picked).map((j) => ({ student_id: s.id, job_id: j })));
    if (!applications.length) {
      toast.error("Add students and choose at least one job.");
      return;
    }
    setSubmitting(true);
    try {
      const res = await batchApi.submit({ applications, target_score_pct: target });
      toast.success(`Queued ${res.count} applications.`);
      await queryClient.invalidateQueries({ queryKey: ["batch-tasks"] });
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not start the batch");
    } finally {
      setSubmitting(false);
    }
  };

  const toggle = (id: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="space-y-8 max-w-7xl mx-auto">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-slate-100 flex items-center gap-2.5">
            <Users className="h-7 w-7 text-blue-600" /> Batch Scoring
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400 max-w-2xl">
            For placement cells: score a whole class against one or more jobs. Each application runs the Career Agent without
            pausing, spread across worker servers.
          </p>
        </div>
        <div className="flex items-center gap-2 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 px-3 py-2 text-sm">
          <Server className="h-4 w-4 text-slate-500" />
          {configured ? (
            <span>
              <span className="font-semibold text-slate-900 dark:text-slate-100">{alive}</span>
              <span className="text-slate-500"> of {workers.length} workers ready</span>
            </span>
          ) : (
            <span className="text-slate-500">No workers configured</span>
          )}
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="rounded-2xl">
          <CardHeader>
            <CardTitle className="text-base">1. Students</CardTitle>
            <CardDescription>Upload resumes (PDF or Word). Names are read from each resume.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <input
              ref={fileInput}
              type="file"
              accept=".pdf,.docx"
              multiple
              className="hidden"
              onChange={(e) => onFiles(e.target.files)}
            />
            <Button variant="outline" className="w-full rounded-xl gap-2" disabled={uploading} onClick={() => fileInput.current?.click()}>
              {uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />} Upload resumes
            </Button>
            {students.length === 0 ? (
              <p className="text-sm text-slate-500">No students yet.</p>
            ) : (
              <ul className="max-h-64 overflow-y-auto divide-y divide-slate-100 dark:divide-slate-800 text-sm">
                {students.map((s) => (
                  <li key={s.id} className="py-2 flex justify-between gap-2">
                    <span className="font-medium text-slate-800 dark:text-slate-200 truncate">{s.name}</span>
                    <span className="text-xs text-slate-400 shrink-0">{s.resumes} resume{s.resumes === 1 ? "" : "s"}</span>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card className="rounded-2xl">
          <CardHeader>
            <CardTitle className="text-base">2. Jobs</CardTitle>
            <CardDescription>Every student is scored against each job you tick.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {jobs.length === 0 ? (
              <p className="text-sm text-slate-500">
                No jobs yet. <Link href="/jobs/new" className="text-blue-600 hover:underline">Add a job</Link>
              </p>
            ) : (
              <ul className="max-h-72 overflow-y-auto space-y-1.5">
                {jobs.map((j) => (
                  <li key={j.id}>
                    <label className={cn(
                      "flex items-start gap-2.5 rounded-xl border px-3 py-2 cursor-pointer text-sm transition-colors",
                      picked.has(j.id) ? "border-blue-400 bg-blue-50/60 dark:bg-blue-950/30" : "border-slate-200 dark:border-slate-800"
                    )}>
                      <input type="checkbox" className="mt-0.5 accent-blue-600" checked={picked.has(j.id)} onChange={() => toggle(j.id)} />
                      <span className="min-w-0">
                        <span className="block font-medium text-slate-800 dark:text-slate-200 truncate">{j.title ?? "Untitled job"}</span>
                        {j.company && <span className="block text-xs text-slate-500">{j.company}</span>}
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card className="rounded-2xl">
          <CardHeader>
            <CardTitle className="text-base">3. Run</CardTitle>
            <CardDescription>
              {students.length} student{students.length === 1 ? "" : "s"} × {picked.size} job{picked.size === 1 ? "" : "s"} ={" "}
              <strong>{students.length * picked.size}</strong> applications
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            <div className="space-y-2">
              <div className="flex items-center justify-between text-sm">
                <label htmlFor="bt" className="font-medium text-slate-700 dark:text-slate-300">Shortlist at</label>
                <span className="font-bold tabular-nums text-blue-600">{target}%</span>
              </div>
              <input id="bt" type="range" min={10} max={100} step={5} value={target} onChange={(e) => setTarget(Number(e.target.value))} className="w-full accent-blue-600" />
            </div>
            <Button
              onClick={submit}
              disabled={submitting || !configured || students.length === 0 || picked.size === 0}
              className="w-full h-11 rounded-xl bg-blue-600 hover:bg-blue-700 text-white gap-2"
            >
              {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />} Score everyone
            </Button>
            {!configured && <p className="text-xs text-slate-500">Start the worker servers (docker compose) to enable batch scoring.</p>}
          </CardContent>
        </Card>
      </div>

      <Card className="rounded-2xl">
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-base">Latest results</CardTitle>
            <CardDescription>
              {tasks.length ? `${done} of ${tasks.length} done · ${met} reached ${tasks[0] ? "the shortlist score" : ""}` : "Results appear here as the workers finish."}
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          {tasks.length === 0 ? (
            <EmptyState icon={Users} title="No batch yet" description="Upload students, tick jobs and press Score everyone." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-slate-500 border-b border-slate-200 dark:border-slate-800">
                    <th className="py-2 pr-3 font-medium">Student</th>
                    <th className="py-2 pr-3 font-medium">Job</th>
                    <th className="py-2 pr-3 font-medium text-right">Before</th>
                    <th className="py-2 pr-3 font-medium text-right">After</th>
                    <th className="py-2 pr-3 font-medium">Result</th>
                    <th className="py-2 font-medium">Worker</th>
                  </tr>
                </thead>
                <tbody>
                  {[...tasks]
                    .sort((a, b) => (b.after ?? -1) - (a.after ?? -1))
                    .map((t) => (
                      <tr key={t.run_id} className="border-b border-slate-100 dark:border-slate-800/60">
                        <td className="py-2.5 pr-3 font-medium text-slate-800 dark:text-slate-200">{t.student ?? "—"}</td>
                        <td className="py-2.5 pr-3 text-slate-600 dark:text-slate-300">{t.job ?? "—"}</td>
                        <td className="py-2.5 pr-3 text-right tabular-nums text-slate-500">{t.before != null ? `${t.before.toFixed(1)}%` : "—"}</td>
                        <td className={cn("py-2.5 pr-3 text-right tabular-nums font-semibold", scoreColor(t.after, target))}>
                          {t.after != null ? `${t.after.toFixed(1)}%` : "—"}
                        </td>
                        <td className="py-2.5 pr-3">
                          {t.status !== "done" ? (
                            <span className="inline-flex items-center gap-1.5 text-xs text-slate-500">
                              <Loader2 className="h-3 w-3 animate-spin" /> {t.status}
                            </span>
                          ) : t.result === "met" ? (
                            <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-700 dark:text-emerald-400">
                              <CheckCircle2 className="h-3.5 w-3.5" /> Shortlist
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-xs font-medium text-amber-700 dark:text-amber-400">
                              <CircleAlert className="h-3.5 w-3.5" /> Below
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 text-xs text-slate-500">{t.worker ?? "—"}{t.attempts > 0 ? ` (moved ${t.attempts}×)` : ""}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
