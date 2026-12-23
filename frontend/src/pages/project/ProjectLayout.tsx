import { createContext, useContext, useMemo } from "react";
import { Center, Loader } from "@mantine/core";
import { Outlet, useParams } from "react-router-dom";
import { useConfig, useProject } from "@/api/hooks";
import type { Project, Role } from "@/api/types";
import { Model } from "@/lib/model";
import { MarkingBanner } from "@/components/MarkingBanner";
import { NotFound } from "@/components/NotFound";
import { markingLevel } from "@/lib/marking";
import { tx } from "@/lib/i18n";

interface ProjectCtx {
  project: Project;
  model: Model;
  key: string;
  can: (role: Role) => boolean;
}

const Ctx = createContext<ProjectCtx | null>(null);
const RANK: Record<Role, number> = { viewer: 0, contributor: 1, reviewer: 2, manager: 3 };

export function useProjectCtx(): ProjectCtx {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useProjectCtx outside ProjectLayout");
  return ctx;
}

export function ProjectLayout() {
  const { projectKey = "" } = useParams();
  const key = projectKey.toUpperCase();
  const project = useProject(key);
  const config = useConfig(key);
  const value = useMemo<ProjectCtx | null>(() => {
    if (!project.data || !config.data) return null;
    const role = project.data.role;
    return {
      project: project.data,
      model: new Model(config.data.config),
      key,
      can: (r: Role) => role !== null && RANK[role] >= RANK[r],
    };
  }, [project.data, config.data, key]);

  if (project.isError) return <NotFound message={tx("Project {key} not found or not accessible.", { key: key })} />;
  if (!value) return <Center mt={80}><Loader /></Center>;
  // the project's default marking, as a band above and below every project page (a label, not access control)
  const level = markingLevel(value.model.config, value.project.marking);
  return (
    <Ctx.Provider value={value}>
      {level && <MarkingBanner level={level} position="top" />}
      <Outlet />
      {level && <MarkingBanner level={level} position="bottom" />}
    </Ctx.Provider>
  );
}
