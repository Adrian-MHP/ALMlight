import { useEffect } from "react";
import { ActionIcon, Anchor, Box, Group, Image, Modal, Paper, SimpleGrid, Text, UnstyledButton } from "@mantine/core";
import { IconChevronLeft, IconChevronRight, IconDownload } from "@tabler/icons-react";
import { downloadUrl } from "@/api/client";
import type { Attachment } from "@/api/types";
import { fmtBytes } from "@/lib/format";
import { tx } from "@/lib/i18n";

/** The image types the server makes thumbnails of (and the browser shows inline). */
const IMAGE = /^image\/(png|jpeg|gif|webp)$/;
export const isImage = (a: Attachment) => IMAGE.test(a.content_type.split(";")[0].trim().toLowerCase());

const base = (project: string, item: string, a: Attachment) => `/projects/${project}/items/${item}/attachments/${a.id}`;

/** The images of an item as a grid of thumbnails (derived by the server, the original is never replaced); a click opens
 *  the original in the lightbox. */
export function ImageGallery({ project, item, images, onOpen }: {
  project: string; item: string; images: Attachment[]; onOpen: (a: Attachment) => void;
}) {
  if (images.length === 0) return null;
  return (
    <SimpleGrid cols={{ base: 2, xs: 3, sm: 4, md: 6 }} spacing="xs" mb="md" data-testid="gallery">
      {images.map((a) => (
        <UnstyledButton key={a.id} onClick={() => onOpen(a)} aria-label={tx("Open {filename}", { filename: a.filename })}
          data-testid="gallery-thumb" data-filename={a.filename}>
          <Paper withBorder radius="sm" p={4}>
            <Image src={downloadUrl(`${base(project, item, a)}/thumbnail?size=256&h=${a.sha256.slice(0, 12)}`)} alt={a.filename}
              h={110} fit="contain" loading="lazy" />
            <Text size="xs" truncate mt={2}>{a.filename}</Text>
          </Paper>
        </UnstyledButton>
      ))}
    </SimpleGrid>
  );
}

/** The original of one image in a large view, with previous / next over the item's images (arrow keys too). */
export function Lightbox({ project, item, images, current, onChange, onClose }: {
  project: string; item: string; images: Attachment[]; current: Attachment | null;
  onChange: (a: Attachment) => void; onClose: () => void;
}) {
  const at = current ? images.findIndex((a) => a.id === current.id) : -1;
  const go = (step: number) => { if (images.length > 1 && at >= 0) onChange(images[(at + step + images.length) % images.length]); };
  useEffect(() => {
    if (!current) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "ArrowLeft") go(-1); else if (e.key === "ArrowRight") go(1); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });  // eslint-disable-line react-hooks/exhaustive-deps -- re-bound on every render so it always sees the current image
  return (
    <Modal opened={!!current} onClose={onClose} size="xl" title={current?.filename} data-testid="lightbox">
      {current && (
        <>
          <Box pos="relative">
            <Image src={downloadUrl(`${base(project, item, current)}?inline=true&h=${current.sha256.slice(0, 12)}`)} alt={current.filename}
              fit="contain" mah="70vh" data-testid="file-preview" />
            {images.length > 1 && (
              <>
                <ActionIcon variant="default" size="lg" radius="xl" pos="absolute" left={4} top="45%" onClick={() => go(-1)} aria-label={tx("Previous image")} data-testid="lightbox-prev"><IconChevronLeft size={18} /></ActionIcon>
                <ActionIcon variant="default" size="lg" radius="xl" pos="absolute" right={4} top="45%" onClick={() => go(1)} aria-label={tx("Next image")} data-testid="lightbox-next"><IconChevronRight size={18} /></ActionIcon>
              </>
            )}
          </Box>
          <Group justify="space-between" mt="xs">
            <Text size="xs" c="dimmed">{at + 1} / {images.length} · {fmtBytes(current.size)}</Text>
            <Anchor size="xs" href={downloadUrl(base(project, item, current))}><IconDownload size={12} style={{ verticalAlign: "middle" }} /> {tx("Download the original")}</Anchor>
          </Group>
        </>
      )}
    </Modal>
  );
}
