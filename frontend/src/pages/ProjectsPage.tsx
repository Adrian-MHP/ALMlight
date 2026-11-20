import { useState } from "react";
import { Alert, Badge, Box, Button, Card, Group, Modal, Select, SimpleGrid, Stack, Text, Textarea, TextInput } from "@mantine/core";
import { IconInfoCircle, IconPlus } from "@tabler/icons-react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useMe, useProjectMutation, useProjects, useTemplates } from "@/api/hooks";
import type { Project } from "@/api/types";
import { PageHeader } from "@/components/PageHeader";
import { useQueryClient } from "@tanstack/react-query";
import { tx } from "@/lib/i18n";

export function ProjectsPage() {
  const me = useMe().data!;
  const { data: projects = [], isLoading } = useProjects();
  const [open, setOpen] = useState(false);
  return (
    <>
      <PageHeader title={tx("All projects")} subtitle={tx("Engineering projects you are a member of")}
        actions={me.is_admin && <Button leftSection={<IconPlus size={16} />} onClick={() => setOpen(true)} data-testid="new-project">{tx("New project")}</Button>} />
      {!isLoading && projects.length === 0 && (
        <Card withBorder p="xl"><Text c="dimmed">{tx("No projects yet. {v}", { v: me.is_admin ? tx("Create the first one.") : tx("Ask an administrator to add you to a project.") })}</Text></Card>
      )}
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }}>
        {projects.map((p) => <ProjectCard key={p.key} p={p} />)}
      </SimpleGrid>
      <CreateProjectModal opened={open} onClose={() => setOpen(false)} />
    </>
  );
}

export function ProjectCard({ p }: { p: Project }) {
  const templateLabel = (useTemplates().data ?? []).find((t) => t.key === p.template_key)?.label ?? p.template_key;
  return (
    <Card withBorder padding="md" component={Link} to={`/p/${p.key}`} className="project-card" data-testid={`project-card-${p.key}`}>
      <Group justify="space-between" mb={6} wrap="nowrap">
        <Group gap="xs" wrap="nowrap" style={{ minWidth: 0, flex: 1 }}>
          <Box className="project-badge">{p.key.slice(0, 2)}</Box>
          <div style={{ minWidth: 0, flex: 1 }}>
            <Text fw={600} truncate>{p.name}</Text>
            <Text size="xs" c="dimmed" className="mono">{p.key}</Text>
          </div>
        </Group>
        {p.role && <Badge variant="light" color="gray" style={{ flexShrink: 0, maxWidth: "none" }}>{p.role}</Badge>}
      </Group>
      <Text size="sm" c="dimmed" lineClamp={2}>{p.description || "—"}</Text>
      <Text size="xs" c="dimmed" mt="sm">{tx("Process template: {template_key}", { template_key: templateLabel })}</Text>
    </Card>
  );
}

function CreateProjectModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const templates = useTemplates().data ?? [];
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [template, setTemplate] = useState<string | null>("systems_engineering");
  const navigate = useNavigate();
  const qc = useQueryClient();
  const create = useProjectMutation(null, () => api.post<Project>("/projects", { key, name, description, template }), {
    success: tx("Project created"),
    onSuccess: (p) => { qc.invalidateQueries({ queryKey: ["projects"] }); qc.invalidateQueries({ queryKey: ["me"] }); onClose(); navigate(`/p/${p.key}`); },
  });
  const tpl = templates.find((t) => t.key === template);
  // grouped by category (the server sends the general templates first); only groups that have a template are shown
  const groups = [{ group: tx("General"), items: templates.filter((t) => (t.category ?? "general") === "general") },
    { group: tx("Safety & Security"), items: templates.filter((t) => t.category === "safety_security") }]
    .filter((g) => g.items.length > 0)
    .map((g) => ({ group: g.group, items: g.items.map((t) => ({ value: t.key, label: t.label })) }));
  return (
    <Modal opened={opened} onClose={onClose} title={tx("New project")} size="lg">
      <Stack>
        <Group grow align="flex-start">
          <TextInput label={tx("Key")} description={tx("2–16 characters, e.g. SENSOR")} value={key} required maxLength={16}
            onChange={(e) => setKey(e.currentTarget.value.toUpperCase().replace(/[^A-Z0-9]/g, ""))} data-testid="project-key" />
          <TextInput label={tx("Name")} value={name} required onChange={(e) => setName(e.currentTarget.value)} data-testid="project-name" />
        </Group>
        <Textarea label={tx("Description")} value={description} onChange={(e) => setDescription(e.currentTarget.value)} autosize minRows={2} />
        <Select label={tx("Process template")} description={tx("Information model: item types, links and workflows (can be tailored later)")}
          data={groups} value={template} onChange={setTemplate} allowDeselect={false} data-testid="template-select" />
        {tpl && <Text size="xs" c="dimmed" data-testid="template-description">{tx("{description} Item types: {item_types}.", { description: tpl.description, item_types: tpl.item_types.join(", ") })}</Text>}
        {tpl && (tpl.standards ?? []).length > 0 && (
          <Group gap={6} data-testid="template-standards">
            <Text size="xs" c="dimmed">{tx("Standards")}</Text>
            {(tpl.standards ?? []).map((s) => <Badge key={s} variant="light" color="gray" style={{ textTransform: "none" }}>{s}</Badge>)}
          </Group>
        )}
        {tpl?.category === "safety_security" && (
          <Alert variant="light" color="blue" icon={<IconInfoCircle size={16} />} data-testid="template-safety-note">
            {tx("These templates structure the work products of the standards. They do not make a product compliant; the organisation's process, evidence and assessment do.")}
          </Alert>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button onClick={() => create.mutate(undefined)} loading={create.isPending} disabled={key.length < 2 || !name.trim()}
            data-testid="project-create">{tx("Create")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
