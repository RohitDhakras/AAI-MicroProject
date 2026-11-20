import type { AgentEvent, MatchBreakdown, MatchItem } from "@/types/agent";

/** What each pipeline step does, in plain words. */
export const STEP_LABEL: Record<string, { title: string; detail: string }> = {
  parse_jd: { title: "Read the job", detail: "Extract the requirements from the job description" },
  score_candidate_versions: { title: "Score your versions", detail: "Match every resume version against the job" },
  select_base_version: { title: "Pick a starting point", detail: "Choose the strongest version to build on" },
  ingest_resume: { title: "Read your resume", detail: "Add the facts in your resume to your profile" },
  tailor_resume: { title: "Tailor", detail: "Write improvements backed by your profile" },
  apply_suggestions: { title: "Apply changes", detail: "Save the verified changes as a new version" },
  verify_match: { title: "Check the score", detail: "Re-score the new version against the job" },
};

const ERROR_TEXT: Record<string, string> = {
  injected_timeout: "it timed out (simulated)",
  injected_error: "it hit an error (simulated)",
  invalid_input: "something in the input was invalid",
  execution_exception: "something went wrong unexpectedly",
  tool_not_found: "the step could not be run",
  tool_timeout: "it took too long and was stopped",
  mcp_unavailable: "the tool server could not be reached",
  mcp_refused: "the tool server refused the request",
};

export const CAUSE_TEXT: Record<string, string> = {
  transient_tool_error: "a temporary problem",
  unsupported_claim_blocked: "a suggestion was blocked because your profile does not support it",
  empty_output: "the step returned nothing",
  low_confidence_source: "the job description was read with low confidence",
  weak_base_version: "your best resume version is a weak fit for this job",
  evidence_gap: "your profile has no evidence for some requirements",
  target_unreachable: "the target can't be reached with what your profile supports",
  wording_gap: "the wording doesn't match the job yet",
  score_below_target: "the score is still below your target",
  invalid_input: "something in the input was invalid",
  tool_timeout: "a step took too long",
};

const ACTION_TEXT: Record<string, string> = {
  retry: "try the step again",
  drop_claim: "drop the unsupported claim and continue",
  switch_base: "start from a different resume version",
  re_tailor: "tailor the resume again",
  substitute: "use a safer way to read the job",
  reroute: "take a different route",
  escalate: "ask you how to continue",
};

export type EventTone = "neutral" | "good" | "warn" | "bad" | "human";

export interface TrailLine {
  seq: number;
  tone: EventTone;
  component: string;
  text: string;
  at: string;
  simulated: boolean;
  viaMcp: boolean;
}

function resultOf(event: AgentEvent): Record<string, unknown> {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  const res = (payload.result ?? payload) as unknown;
  return res && typeof res === "object" && !Array.isArray(res) ? (res as Record<string, unknown>) : {};
}

function stepOf(summary: string): string {
  const m = /\b(parse_jd|score_candidate_versions|select_base_version|ingest_resume|tailor_resume|apply_suggestions|verify_match)\b/.exec(summary);
  return m ? STEP_LABEL[m[1]].title.toLowerCase() : "a step";
}

function capital(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** Turn one trail event into a plain sentence with a tone. */
export function describeEvent(event: AgentEvent): TrailLine {
  const res = resultOf(event);
  const base = {
    seq: event.seq,
    component: event.agent_name,
    at: event.created_at,
    simulated: Boolean(res.simulated),
    viaMcp: / via MCP/.test(event.summary),
  };
  const summary = event.summary ?? "";
  switch (event.event_type) {
    case "PLAN_CREATED": {
      const m = /(\d+) steps/.exec(summary);
      return { ...base, tone: "neutral", text: `Made a plan${m ? ` with ${m[1]} steps` : ""}.` };
    }
    case "STEP_EXECUTED": {
      const what = capital(stepOf(summary));
      if (res.ok) return { ...base, tone: "good", text: `${what}: done.` };
      const why = ERROR_TEXT[String(res.error_code)] ?? "it did not work";
      return { ...base, tone: "bad", text: `${what}: failed because ${why}.` };
    }
    case "STEP_VERIFIED": {
      const what = capital(stepOf(summary));
      const ok = ["passed", "pass", "ok", "success", "met", "achieved"].includes(String(res.status ?? "").toLowerCase());
      return ok
        ? { ...base, tone: "good", text: `${what}: checked, looks good.` }
        : { ...base, tone: "warn", text: `${what}: checked, not good enough yet.` };
    }
    case "DIAGNOSIS":
      return { ...base, tone: "warn", text: `Found the problem: ${CAUSE_TEXT[String(res.cause)] ?? String(res.cause ?? "unknown")}.` };
    case "ALTERNATIVES": {
      const alts = Array.isArray(res.alternatives) ? (res.alternatives as Array<Record<string, unknown>>) : [];
      const names = alts.map((a) => ACTION_TEXT[String(a.action)] ?? String(a.action));
      return { ...base, tone: "neutral", text: `Options considered: ${names.length ? names.join("; ") : "none"}.` };
    }
    case "DECISION":
      return { ...base, tone: "neutral", text: `Decided to ${ACTION_TEXT[String(res.action)] ?? String(res.action)}.` };
    case "PLAN_REVISED":
      return { ...base, tone: "neutral", text: "Updated the plan and kept the work already done." };
    case "ESCALATION":
      return { ...base, tone: "human", text: "Paused and asked you how to continue." };
    case "HUMAN_RESPONSE": {
      const act = String((event.payload ?? {}).action ?? "");
      const text =
        { evidence_added: "You added evidence.", accept_gap: "You accepted the best result.", abort: "You stopped the run." }[act] ??
        "You answered.";
      return { ...base, tone: "human", text };
    }
    case "RUN_RESUMED":
      return { ...base, tone: "neutral", text: "Continued the run, keeping the finished steps." };
    case "ERROR":
      return { ...base, tone: "bad", text: "Something went wrong inside the agent." };
    default:
      return { ...base, tone: "neutral", text: summary };
  }
}

/** The last successful verify_match result: score breakdown and requirement items. */
export function latestMatch(events: AgentEvent[]): {
  score: number | null;
  breakdown: MatchBreakdown | null;
  items: MatchItem[];
  versionId: string | null;
} {
  for (let i = events.length - 1; i >= 0; i -= 1) {
    const e = events[i];
    if (e.event_type !== "STEP_EXECUTED" || !/verify_match/.test(e.summary)) continue;
    const res = resultOf(e);
    if (!res.ok) continue;
    const data = (res.data ?? {}) as Record<string, unknown>;
    return {
      score: typeof data.match_score === "number" ? data.match_score : null,
      breakdown: (data.breakdown as MatchBreakdown) ?? null,
      items: Array.isArray(data.match_items) ? (data.match_items as MatchItem[]) : [],
      versionId: typeof data.version_id === "string" ? data.version_id : null,
    };
  }
  return { score: null, breakdown: null, items: [], versionId: null };
}

/** Tool calls made by the Executor, for the technical view. */
export function toolCalls(events: AgentEvent[]) {
  return events
    .filter((e) => e.event_type === "STEP_EXECUTED")
    .map((e) => {
      const res = resultOf(e);
      const m = /Executed (\w+) \(attempt (\d+)\)/.exec(e.summary);
      return {
        seq: e.seq,
        tool: m?.[1] ?? "?",
        attempt: Number(m?.[2] ?? 1),
        ok: Boolean(res.ok),
        error: res.error_code ? String(res.error_code) : null,
        viaMcp: / via MCP/.test(e.summary),
        simulated: Boolean(res.simulated),
        at: e.created_at,
      };
    });
}

export const STATUS_META: Record<string, { label: string; className: string }> = {
  running: { label: "Running", className: "bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-950/50 dark:text-blue-300 dark:border-blue-900" },
  queued: { label: "Queued", className: "bg-slate-50 text-slate-600 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700" },
  awaiting_human: { label: "Needs your input", className: "bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-900" },
  succeeded: { label: "Finished", className: "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300 dark:border-emerald-900" },
  escalated: { label: "Stopped", className: "bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700" },
  failed: { label: "Failed", className: "bg-red-50 text-red-700 border-red-200 dark:bg-red-950/40 dark:text-red-300 dark:border-red-900" },
};

export function scoreColor(score: number | null | undefined, target?: number): string {
  if (score == null) return "text-slate-400";
  if (target != null && score >= target) return "text-emerald-600 dark:text-emerald-400";
  if (score >= 40) return "text-blue-600 dark:text-blue-400";
  return "text-amber-600 dark:text-amber-400";
}

export function uniq<T>(items: T[]): T[] {
  return Array.from(new Set(items));
}

/** "v1.2" for both "1.2" and "v1.2". */
export function versionLabel(version: string | null | undefined): string {
  if (!version) return "";
  return /^v/i.test(version) ? version : `v${version}`;
}
