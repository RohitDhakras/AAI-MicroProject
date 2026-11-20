import { apiClient, authHeaders } from "./client";
import type {
  AgentConfig,
  AgentEvent,
  BatchStudent,
  BatchSummary,
  BatchTask,
  RunDetail,
  RunSummary,
  StartRunPayload,
  WorkerSnapshot,
} from "@/types/agent";

const baseUrl = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export const agentApi = {
  listRuns: () => apiClient.get<RunSummary[]>("/api/v1/agent/runs"),
  getRun: (id: string) => apiClient.get<RunDetail>(`/api/v1/agent/runs/${id}`),
  getEvents: (id: string) => apiClient.get<AgentEvent[]>(`/api/v1/agent/runs/${id}/events`),
  startRun: (payload: StartRunPayload) => apiClient.post<{ id: string; status: string }>("/api/v1/agent/runs", payload),
  respond: (id: string, action: string) =>
    apiClient.post<{ status: string }>(`/api/v1/agent/runs/${id}/respond`, { action }),
  getConfig: () => apiClient.get<AgentConfig>("/api/v1/agent/config"),
};

export const batchApi = {
  workers: () =>
    apiClient.get<{ configured: boolean; strategy: string | null; strategies: string[]; workers: WorkerSnapshot[] }>(
      "/api/v1/cluster/workers"
    ),
  students: () => apiClient.get<BatchStudent[]>("/api/v1/cluster/students"),
  tasks: (batchId?: string) =>
    apiClient.get<BatchTask[]>(`/api/v1/cluster/tasks${batchId ? `?batch_id=${encodeURIComponent(batchId)}` : ""}`),
  batches: () => apiClient.get<BatchSummary[]>("/api/v1/cluster/batches"),
  submit: (payload: { applications: { student_id: string; job_id: string }[]; target_score_pct: number; strategy?: string }) =>
    apiClient.post<{ batch_id: string; count: number }>("/api/v1/cluster/batch", payload),
  taskDetails: (runId: string) => apiClient.get<Record<string, unknown>>(`/api/v1/cluster/tasks/${runId}`),
  async uploadStudents(files: File[]): Promise<{ added: string[]; skipped: string[] }> {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    const res = await fetch(`${baseUrl}/api/v1/cluster/students/bulk`, { method: "POST", body: form, headers: authHeaders() });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : `Upload failed (${res.status})`);
    }
    return res.json();
  },
};

/** Download a resume version as a formatted PDF or Word file. */
export async function downloadResume(
  resumeId: string,
  versionId: string,
  format: "pdf" | "docx",
  template: "classic" | "modern" = "classic"
): Promise<void> {
  const url = `${baseUrl}/api/v1/resumes/${resumeId}/versions/${versionId}/export?format=${format}&template=${template}`;
  const res = await fetch(url, { headers: authHeaders() });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `Download failed (${res.status})`);
  }
  const blob = await res.blob();
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = match?.[1] ?? `resume.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}
