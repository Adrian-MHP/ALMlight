import { useEffect, useState } from "react";
import { Alert, Badge, Button, Card, FileInput, Group, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconUpload } from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { postCiImport } from "@/api/hooks";
import type { CiImportReport } from "@/api/types";
import { RESULT_COLORS } from "@/components/RunParts";
import { tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

const FORMATS = [
  { value: "auto", label: tx("Detect automatically") },
  { value: "junit", label: tx("JUnit XML") },
  { value: "testng", label: tx("TestNG XML") },
  { value: "nunit", label: tx("NUnit XML (2.6 and 3)") },
  { value: "xunit", label: tx("xUnit.net XML") },
  { value: "trx", label: tx("Visual Studio TRX") },
  { value: "robot", label: tx("Robot Framework output.xml") },
  { value: "cucumber", label: tx("Cucumber JSON") },
  { value: "behave", label: tx("behave JSON") },
];

/** What the server read the file as (the request value is "nunit" for both NUnit versions). */
const READ_AS: Record<string, string> = {
  junit: "JUnit XML", testng: "TestNG XML", nunit3: "NUnit 3 XML", nunit2: "NUnit 2.6 XML", xunit: "xUnit.net XML",
  trx: "Visual Studio TRX", robot: "Robot Framework", cucumber: "Cucumber JSON", behave: "behave JSON",
};

function ignoredText(k: string, n: number): string {
  return k === "setup_teardown" ? tx("{n} setup/teardown method(s) ignored", { n }) : k === "background" ? tx("{n} background step group(s) ignored", { n }) : `${k}: ${n}`;
}

/** CI results (JUnit, TestNG, NUnit, xUnit, TRX, Robot, Cucumber, behave): preview first, then the import creates a run. */
export function CiImport() {
  const { key, can } = useProjectCtx();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [format, setFormat] = useState<string>("auto");
  const [build, setBuild] = useState("");
  const [environment, setEnvironment] = useState("");
  const [variant, setVariant] = useState("");
  const [preview, setPreview] = useState<CiImportReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"preview" | "import" | null>(null);
  useEffect(() => { setPreview(null); setError(null); }, [file, format, build, environment, variant]);
  if (!can("contributor")) return <Text c="dimmed">{tx("Contributors can import CI results.")}</Text>;

  const opts = { format, build, environment, variant };
  const run = async (dry: boolean) => {
    if (!file) return;
    setBusy(dry ? "preview" : "import");
    setError(null);
    try {
      const r = await postCiImport(key, file, { ...opts, dry_run: dry });
      if (dry) { setPreview(r); return; }
      notifications.show({ color: "teal", message: tx("Created {run}", { run: r.run }) });
      await qc.invalidateQueries({ queryKey: ["p", key] });
      navigate(`/p/${key}/items/${r.run}?tab=records`);
    } catch (e) {
      setPreview(null);
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };
  return (
    <Card withBorder maw={820} data-testid="ci-import">
      <Stack>
        <Text size="sm">
          {tx("Upload a test result file of a CI run: JUnit (pytest, JUnit, CTest, GoogleTest, …), TestNG, NUnit, xUnit.net, Visual Studio TRX, Robot Framework, Cucumber or behave. Results are matched to test cases by their")} <b>{tx("Automation ID")}</b> (<code>classname.name</code> {tx("or")} <code>name</code>{tx(") or by an item key in the test name, e.g.")} <code>test_TC-12_range</code>{tx(". CI pipelines can call the same endpoint with an API token.")}
        </Text>
        <Group grow align="flex-start">
          <FileInput label={tx("Result file")} accept=".xml,.json,.trx" value={file} onChange={setFile} leftSection={<IconUpload size={16} />} data-testid="ci-file" />
          <Select label={tx("Format")} data={FORMATS} value={format} onChange={(v) => setFormat(v ?? "auto")} allowDeselect={false} data-testid="ci-format" />
        </Group>
        <Group grow>
          <TextInput label={tx("Build / sample")} value={build} onChange={(e) => setBuild(e.currentTarget.value)} />
          <TextInput label={tx("Environment")} value={environment} onChange={(e) => setEnvironment(e.currentTarget.value)} placeholder="CI" description={tx("Empty: taken from the file")} />
          <TextInput label={tx("Variant key")} value={variant} onChange={(e) => setVariant(e.currentTarget.value)} placeholder={tx("VAR-1")} />
        </Group>
        <Group>
          <Button variant="light" onClick={() => run(true)} disabled={!file || busy === "import"} loading={busy === "preview"} data-testid="ci-preview">{tx("Preview")}</Button>
          <Button onClick={() => run(false)} disabled={!file || busy === "preview"} loading={busy === "import"} data-testid="ci-import-run">{tx("Import")}</Button>
        </Group>
        {error && <Alert color="red" title={tx("The file cannot be imported")} data-testid="ci-error">{error}</Alert>}
        {preview && (
          <Alert color="blue" title={tx("Preview: {matched} of {cases} test(s) match a test case", { matched: preview.matched, cases: preview.cases })} data-testid="ci-preview-result">
            <Stack gap={6}>
              <Group gap={6}>
                <Badge variant="outline" color="gray" data-testid="ci-detected">{tx("Read as {format}", { format: READ_AS[preview.format] ?? preview.format })}</Badge>
                <Badge color="green" variant="light" data-testid="ci-matched">{tx("matched: {n}", { n: preview.matched })}</Badge>
                <Badge color={preview.unmatched.length ? "orange" : "gray"} variant="light" data-testid="ci-unmatched">{tx("unmatched: {n}", { n: preview.unmatched_total ?? preview.unmatched.length })}</Badge>
                {Object.entries(preview.summary).map(([k, v]) => <Badge key={k} color={RESULT_COLORS[k]} variant="light">{k}: {v}</Badge>)}
                {Object.entries(preview.ignored ?? {}).map(([k, v]) => <Badge key={k} color="gray" variant="outline" data-testid={`ci-ignored-${k}`}>{ignoredText(k, v)}</Badge>)}
              </Group>
              {preview.unmatched.length > 0 && <Text size="xs">{tx("Unmatched tests: {unmatched}{v}", { unmatched: preview.unmatched.slice(0, 10).join(", "), v: (preview.unmatched_total ?? preview.unmatched.length) > 10 ? " …" : "" })}</Text>}
              {!!preview.ambiguous?.length && <Text size="xs">{tx("Ambiguous automation IDs (used by several test cases, not matched): {ids}", { ids: preview.ambiguous.slice(0, 10).join(", ") })}</Text>}
              {!!preview.preview?.length && (
                <Table.ScrollContainer minWidth={520} mah={260}>
                  <Table stickyHeader data-testid="ci-preview-table">
                    <Table.Thead><Table.Tr><Table.Th>{tx("Test in the file")}</Table.Th><Table.Th>{tx("Test case")}</Table.Th><Table.Th>{tx("Result")}</Table.Th></Table.Tr></Table.Thead>
                    <Table.Tbody>
                      {preview.preview.map((p, i) => (
                        <Table.Tr key={i} data-testid={`ci-preview-row-${p.test_case ?? i}`}>
                          <Table.Td><Text size="xs" className="mono">{p.name}</Text></Table.Td>
                          <Table.Td><Text size="xs" className="mono">{p.test_case ?? "–"}</Text></Table.Td>
                          <Table.Td><Badge size="xs" variant="light" color={RESULT_COLORS[p.result]}>{p.result}</Badge></Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              )}
              <Text size="xs" c="dimmed">{tx("Nothing has been created yet: Import creates a new test run.")}</Text>
            </Stack>
          </Alert>
        )}
      </Stack>
    </Card>
  );
}
