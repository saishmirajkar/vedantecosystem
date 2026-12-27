import { useAuth } from "@/lib/auth";

/** The development in focus: the selected project, else the homeowner's own flat's development. */
export function useDevelopmentId(): string | null {
  const { projectId, me } = useAuth();
  return projectId ?? me?.units[0]?.project_id ?? me?.projects[0]?.id ?? null;
}

export const AGENT_NAMES: Record<string, string> = {
  maintenance: "Maintenance & Repairs", contractors: "Contractors", finance: "Finance", insurance: "Insurance",
  communication: "Homeowner Communication", compliance: "Compliance",
};

export const PERILS = ["escape_of_water", "storm", "fire", "impact", "vandalism", "subsidence", "other"] as const;
