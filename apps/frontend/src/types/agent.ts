export type RunStatus = "running" | "awaiting_human" | "succeeded" | "escalated" | "failed" | "queued" | string;

export type StepStatus = "pending" | "running" | "achieved" | "failed" | "superseded" | string;

export interface AgentStep {
  key: string;
  tool: string;
  depends_on: string[];
  success_criteria: string;
  status: StepStatus;
  attempt_count: number;
  reroute_count: number;
  plan_revision: number;
}

export interface EscalationOption {
  action: "evidence_added" | "accept_gap" | "abort" | string;
  label: string;
  effect: string;
}

export interface Escalation {
  reason: string;
  failed_step: string | null;
  cause: string;
  gaps: string[];
  target_score_pct: number;
  closest_score_pct: number | null;
  authority_limit: string;
  options: EscalationOption[];
}

export interface RunArtifacts {
  requirement_count?: number;
  version_scores?: Record<string, number>;
  version_labels?: Record<string, string>;
  version_gaps?: Record<string, string[]>;
  base_version_id?: string;
  current_version_id?: string;
  created_versions?: string[];
  best_score_pct?: number;
  blocked_claims?: unknown[];
  ingested?: { skills?: string[]; projects?: string[]; experience?: string[] };
  human_rounds?: number;
  [key: string]: unknown;
}

export interface RunSummary {
  id: string;
  status: RunStatus;
  job_id: string | null;
  target_score_pct: number;
  best_score_pct: number | null;
  applied_resume_version_id: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface RunDetail extends RunSummary {
  input_data: Record<string, unknown>;
  plan: AgentStep[];
  pending_escalation: Escalation | null;
  result_data: { artifacts?: RunArtifacts; escalation?: Escalation; human_decision?: string };
}

export interface AgentEvent {
  seq: number;
  event_type: string;
  agent_name: string;
  source: string;
  summary: string;
  payload: Record<string, unknown> | null;
  created_at: string;
}

export interface AgentConfig {
  fault_injection_enabled: boolean;
  tools: string[];
  fault_modes: string[];
  max_attempts_per_step: number;
  max_reroutes_per_step: number;
  max_iterations: number;
}

export interface StartRunPayload {
  job_id: string;
  target_score_pct: number;
  base_resume_version_id?: string;
  fault_injection?: { tool: string; mode: string; affected_attempts: number[] };
}

export interface MatchItem {
  label: string;
  required: boolean;
  matched: boolean;
  status: string;
  score: number;
}

export interface MatchBreakdown {
  required_skills?: number;
  preferred_skills?: number;
  experience_relevance?: number;
  project_relevance?: number;
  semantic_alignment?: number;
}

// ---------------------------------------------------------------- batch scoring

export interface BatchStudent {
  id: string;
  name: string;
  resumes: number;
  resume: string;
}

export interface BatchTask {
  run_id: string;
  batch_id: string;
  status: string;
  worker: string | null;
  attempts: number;
  student: string | null;
  job: string | null;
  before: number | null;
  after: number | null;
  result: "met" | "below" | null;
  waited_s: number | null;
  took_s: number | null;
}

export interface BatchSummary {
  batch_id: string;
  strategy: string;
  tasks: number;
  done: number;
  total_seconds: number | null;
  avg_seconds: number | null;
  per_worker: Record<string, number>;
}

export interface WorkerSnapshot {
  name: string;
  alive?: boolean;
  enabled?: boolean;
  running?: number;
  capacity?: number;
  [key: string]: unknown;
}
